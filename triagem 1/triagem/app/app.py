from flask import Flask, render_template, request, redirect, session, jsonify, flash, send_file
from openai import OpenAI
import psycopg2
import json
import os
import re
from datetime import datetime
from functools import wraps
from io import BytesIO
from ldap3 import Server, Connection, ALL, SUBTREE
import sqlite3
try:
    from openpyxl import load_workbook
except ImportError:
    load_workbook = None

app = Flask(__name__)
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'segredo123')
openai_api_key = os.environ.get('OPENAI_API_KEY')
client = OpenAI(api_key=openai_api_key) if openai_api_key else None
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(BASE_DIR, 'database.db')


def normalizar_perfil(perfil):
    return (str(perfil or 'consulta')).strip().lower()


def usuario_eh_admin():
    return normalizar_perfil(session.get('perfil')) == 'admin'


def ensure_default_admin_user():
    """Garante que exista um usuário admin no banco SQLite do projeto."""
    conn = sqlite3.connect(DATABASE_PATH)
    cur = conn.cursor()
    cur.execute('''CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario TEXT UNIQUE,
        senha TEXT,
        perfil TEXT DEFAULT 'consulta'
    )''')
    usuario_columns = {
        column[1] for column in cur.execute('PRAGMA table_info(usuarios)').fetchall()
    }
    if 'perfil' not in usuario_columns:
        cur.execute("ALTER TABLE usuarios ADD COLUMN perfil TEXT DEFAULT 'consulta'")

    cur.execute("SELECT 1 FROM usuarios WHERE usuario = 'admin'")
    if cur.fetchone() is None:
        cur.execute(
            "INSERT INTO usuarios (usuario, senha, perfil) VALUES (?, ?, 'admin')",
            ('admin', 'admin123')
        )
    else:
        cur.execute(
            "UPDATE usuarios SET senha = 'admin123', perfil = 'admin' WHERE usuario = 'admin'"
        )

    cur.execute(
        "INSERT INTO usuarios (usuario, senha, perfil) VALUES (?, ?, ?) "
        "ON CONFLICT(usuario) DO UPDATE SET senha = excluded.senha, perfil = excluded.perfil",
        ('teste', 'teste123', 'consulta')
    )

    conn.commit()
    conn.close()


@app.after_request
def desabilitar_cache_das_paginas(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response

# Global flag to track if using mock database
USE_MOCK_DATABASE = False


def autenticar_ad(usuario, senha):
    """Autentica usuário no Active Directory"""
    try:
        server = Server(
            'adpx01.saude.mg.gov.br',
            port=636,
            use_ssl=True,
            get_info=ALL
        )
        conn = Connection(
            server,
            user=f"{usuario}@saude.mg.gov.br",
            password=senha,
            auto_bind=True
        )
        return conn
    except Exception as e:
        print(f"Erro LDAP: {e}")
        return None


def obter_grupos_ad(conn, usuario):
    """Obtém grupos do Active Directory para o usuário"""
    conn.search(
        search_base='DC=saude,DC=mg,DC=gov,DC=br',
        search_filter=f'(sAMAccountName={usuario})',
        search_scope=SUBTREE,
        attributes=['memberOf']
    )
    if not conn.entries:
        return []
    grupos = []
    for grupo in conn.entries[0].memberOf:
        grupos.append(str(grupo))
    return grupos


def obter_perfil(grupos):
    """Determina o perfil do usuário com base nos grupos AD"""
    for grupo in grupos:
        grupo = grupo.upper()
        if 'GG_DIMENSIONASES_ADMIN' in grupo:
            return 'admin'
        if 'GG_DIMENSIONASES_GESTOR' in grupo:
            return 'gestor'
        if 'GG_DIMENSIONASES_ANALISTA' in grupo:
            return 'analista'
        if 'GG_DIMENSIONASES_CONSULTA' in grupo:
            return 'consulta'
    return None


def require_login(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'usuario' not in session:
            return redirect('/login')
        return f(*args, **kwargs)
    return decorated


def require_role(*roles):
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            perfil = normalizar_perfil(session.get('perfil'))
            perfis_permitidos = {normalizar_perfil(role) for role in roles}
            if perfil not in perfis_permitidos:
                return "Acesso negado", 403
            return f(*args, **kwargs)
        return wrapped
    return decorator


def get_db_connection():
    global USE_MOCK_DATABASE

    # Use SQLite locally; PostgreSQL is enabled explicitly in production.
    try:
        use_postgres = os.environ.get('USE_POSTGRES', '').lower() in {'1', 'true', 'yes'}
        if not use_postgres:
            raise psycopg2.OperationalError('PostgreSQL desabilitado no ambiente local')
        return psycopg2.connect(
            host="10.14.8.144",
            database="triagemdb",
            user="triagemapp",
            password="P8Y%Q@pa7sC5",
            port="5432",
            connect_timeout=5
        )
    except (psycopg2.OperationalError, Exception):
        USE_MOCK_DATABASE = False
        try:
            conn = sqlite3.connect(
                DATABASE_PATH,
                check_same_thread=False
            )
            
            # SQLite adapter para converter %s para ?
            class SQLiteCursorAdapter:
                def __init__(self, cur):
                    self._cur = cur
                def execute(self, sql, params=None):
                    if params is None:
                        return self._cur.execute(sql)
                    sql2 = sql.replace('%s', '?')
                    return self._cur.execute(sql2, params)
                def executemany(self, sql, seq_of_params):
                    sql2 = sql.replace('%s', '?')
                    return self._cur.executemany(sql2, seq_of_params)
                def fetchone(self):
                    return self._cur.fetchone()
                def fetchall(self):
                    return self._cur.fetchall()
                def __getattr__(self, name):
                    return getattr(self._cur, name)

            class SQLiteConnectionAdapter:
                def __init__(self, conn):
                    self._conn = conn
                def cursor(self):
                    return SQLiteCursorAdapter(self._conn.cursor())
                def commit(self):
                    return self._conn.commit()
                def close(self):
                    return self._conn.close()
                def __getattr__(self, name):
                    return getattr(self._conn, name)

            # Ensure schema exists in the sqlite DB
            cur = conn.cursor()
            cur.execute('''CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario TEXT UNIQUE,
                senha TEXT,
                perfil TEXT DEFAULT 'consulta'
            )''')
            usuario_columns = {
                column[1] for column in cur.execute('PRAGMA table_info(usuarios)').fetchall()
            }
            if 'perfil' not in usuario_columns:
                cur.execute("ALTER TABLE usuarios ADD COLUMN perfil TEXT DEFAULT 'consulta'")
            cur.execute(
                "UPDATE usuarios SET perfil = 'admin' WHERE usuario IN ('admin', 'admin.teste@exemplo.com')"
            )
            cur.execute('''CREATE TABLE IF NOT EXISTS setores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT,
                informacao TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )''')
            cur.execute('''CREATE TABLE IF NOT EXISTS atividades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                setor_nome TEXT,
                produto TEXT,
                atividades TEXT,
                comentarios TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                executor TEXT,
                tempo TEXT,
                volume TEXT,
                frequencia TEXT,
                cargaMes TEXT,
                cargaAno TEXT,
                usuario_id TEXT,
                allowed_users TEXT
            )''')
            atividade_columns = {
                column[1] for column in cur.execute('PRAGMA table_info(atividades)').fetchall()
            }
            atividade_columns_to_add = {
                'executor': 'TEXT',
                'tempo': 'TEXT',
                'volume': 'TEXT',
                'frequencia': 'TEXT',
                'cargaMes': 'TEXT',
                'cargaAno': 'TEXT',
                'usuario_id': 'TEXT',
                'allowed_users': 'TEXT'
            }
            for column_name, column_type in atividade_columns_to_add.items():
                if column_name not in atividade_columns:
                    cur.execute(
                        f'ALTER TABLE atividades ADD COLUMN {column_name} {column_type}'
                    )
            cur.execute('''CREATE TABLE IF NOT EXISTS resultados (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                setor_nome TEXT,
                executor TEXT,
                produto TEXT,
                atividades TEXT,
                comentarios TEXT,
                tempo TEXT,
                volume TEXT,
                frequencia TEXT,
                cargaMes TEXT,
                cargaAno TEXT,
                usuario_id TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )''')
            conn.commit()
            return SQLiteConnectionAdapter(conn)
        except Exception as e:
            print(f"Erro ao conectar SQLite: {e}")
            USE_MOCK_DATABASE = True
            return None


# Complete DEFAULT_UNIDADES_DATA
DEFAULT_UNIDADES_DATA = {
    'SUPERINTENDÊNCIA DE PLANEJAMENTO E FINANÇAS': {
        'inferiores': [
            '-',
            'DIRETORIA DE ESTRUTURAÇÃO E FINANCIAMENTO DA ATENÇÃO PRIMÁRIA EM SAÚDE',
            'DIRETORIA DE GESTÃO DA INTEGRALIDADE DO CUIDADO',
            'DIRETORIA DE POLÍTICAS DE ATENÇÃO PRIMÁRIA EM SAÚDE',
            'DIRETORIA DE PROMOÇÃO DA SAÚDE E POLÍTICAS DE EQUIDADE',
            'SUPERINTENDÊNCIA DE ATENÇÃO PRIMÁRIA',
            'ASSESSORIA ESTRATÉGICA',
            'DIRETORIA DE INFRAESTRUTURA FÍSICA E ENGENHARIA',
            'SUPERINTENDÊNCIA DE INFRAESTRUTURA, LOGÍSTICA E CONTRATAÇÕES',
            'DIRETORIA DE COMPRAS E CONTRATOS',
            'DIRETORIA DE LOGÍSTICA',
            'DIRETORIA DE PATRIMÔNIO',
            'DIRETORIA DE VIGILÂNCIA DE CONDIÇÕES CRÔNICAS',
            'DIRETORIA DE VIGILÂNCIA DE DOENÇAS TRANSMISSÍVEIS E IMUNIZAÇÃO',
            'DIRETORIA DE VIGILÂNCIA EM SAÚDE AMBIENTAL E SAÚDE DO TRABALHADOR',
            'SUPERINTENDÊNCIA DE VIGILÂNCIA EPIDEMIOLÓGICA',
            'DIRETORIA DE VIGILÂNCIA EM ALIMENTOS',
            'DIRETORIA DE VIGILÂNCIA EM ESTRUTURA FÍSICA',
            'DIRETORIA DE VIGILÂNCIA EM MEDICAMENTOS E CONGÊNERES',
            'DIRETORIA DE VIGILÂNCIA EM SERVIÇOS DE SAÚDE',
            'SUPERINTENDÊNCIA DE VIGILÂNCIA SANITÁRIA',
            'DIRETORIA DE CONTABILIDADE E FINANÇAS',
            'DIRETORIA DE CONVÊNIOS E RESOLUÇÕES',
            'DIRETORIA DE PLANEJAMENTO E ORÇAMENTO',
            'DIRETORIA DE PRESTAÇÃO DE CONTAS',
            'SUPERINTENDÊNCIA DE PLANEJAMENTO E FINANÇAS',
            'ASSESSORIA DE COMUNICAÇÃO SOCIAL',
            'GABINETE',
            'ASSESSORIA JURÍDICA',
            'SUBSECRETARIA DE REDES DE ATENÇÃO À SAÚDE',
            'DIRETORIA DE ESTRATÉGIAS EM REGULAÇÃO ELETIVA',
            'DIRETORIA DE REGULAÇÃO DO ACESSO DE URGÊNCIA E EMERGÊNCIA',
            'SUPERINTENDÊNCIA DE REGULAÇÃO DO ACESSO',
            'SUBSECRETARIA DE GESTÃO E FINANÇAS',
            'DIRETORIA DE PLANEJAMENTO E DESENVOLVIMENTO HUMANO',
            'DIRETORIA DE RECURSOS HUMANOS',
            'ASSESSORIA DE TECNOLOGIA E INFORMAÇÃO',
            'SUPERINTENDÊNCIA DE GESTÃO E DESENVOLVIMENTO DE PESSOAS',
            'SUBSECRETARIA DE ACESSO A SERVIÇOS DE SAÚDE',
            'SUBSECRETARIA DE REGIONALIZAÇÃO',
            'AUDITORIA DO SUS-MG',
            'CONTROLADORIA SETORIAL',
            'DIRETORIA DE DISTRIBUIÇÃO DE MEDICAMENTOS',
            'DIRETORIA DE PLANEJAMENTO E AQUISIÇÃO DE MEDICAMENTOS',
            'DIRETORIA DE POLÍTICAS DE ASSISTÊNCIA FARMACÊUTICA',
            'SUPERINTENDÊNCIA DE ASSISTÊNCIA FARMACÊUTICA',
            'SUBSECRETARIA DE VIGILÂNCIA EM SAÚDE',
            'DIRETORIA DE CUMPRIMENTO DE DECISÕES JUDICIAIS',
            'DIRETORIA DE INTELIGÊNCIA EM JUDICIALIZAÇÃO',
            'SUPERINTENDÊNCIA DE JUDICIALIZAÇÃO DA SAÚDE',
            'ASSESSORIA DE PARCERIAS',
            'DIRETORIA DE ATENÇÃO HOSPITALAR E URGÊNCIA E EMERGÊNCIA',
            'DIRETORIA DE ESTRUTURAÇÃO HOSPITALAR E DE URGÊNCIA E EMERGÊNCIA',
            'SUPERINTENDÊNCIA DE POLÍTICAS DE ATENÇÃO HOSPITALAR',
            'DIRETORIA DE POLÍTICAS E ESTRUTURAÇÃO DA ATENÇÃO ESPECIALIZADA',
            'DIRETORIA DE POLÍTICAS ESTRATÉGICAS',
            'SUPERINTENDÊNCIA DE ATENÇÃO ESPECIALIZADA',
            'DIRETORIA DE CONTRATOS ASSISTENCIAIS',
            'DIRETORIA DE PROCESSAMENTO DE PRODUÇÃO DE MÉDIA E ALTA COMPLEXIDADE',
            'DIRETORIA DE PROGRAMAÇÃO PACTUADA E INTEGRADA',
            'SUPERINTENDÊNCIA DE CONTRATAÇÃO E PROCESSAMENTO DE SERVIÇOS DE SAÚDE',
            'DIRETORIA DE ARTICULAÇÃO REGIONAL DE POLÍTICAS DE SAÚDE',
            'DIRETORIA DE MONITORAMENTO DE POLÍTICAS DE SAÚDE',
            'SUPERINTENDÊNCIA DE INTEGRAÇÃO REGIONAL'
        ],
        'informais': [
            '-',
            'COORDENAÇÃO DE ACOMPANHAMENTO DAS PRESTAÇÕES DE CONTAS DAS REGIÕES',
            'COORDENAÇÃO DE ANÁLISE FINANCEIRA',
            'COORDENAÇÃO DE CONTABILIDADE',
            'COORDENAÇÃO DE ACOMPANHAMENTO DE DESPESAS',
            'COORDENAÇÃO DE EMPENHO E LIQUIDACAO',
            'COORDENAÇÃO DE EXECUCAO DE DESPESA',
            'COORDENAÇÃO DE EMENDAS E MONITORAMENTO DE RECURSOS FEDERAIS',
            'COORDENAÇÃO DE FORMALIZACAO DE CONVENIOS',
            'COORDENAÇÃO DE FORMALIZACAO DE EMENDAS ESTADUAIS',
            'COORDENAÇÃO DE MONITORAMENTO FINANCEIRO E ORCAMENTARIO DE RESOLUCOES',
            'COORDENAÇÃO DE EXECUCAO ORCAMENTARIA',
            'COORDENAÇÃO DE PLANEJAMENTO ORCAMENTARIO',
            'NUCLEO DE ECONOMIA DA SAUDE',
            'COORDENAÇÃO DE ACOMPANHAMENTO E RESPONSABILIZACAO DE CONVENIOS',
            'COORDENAÇÃO DE INSTRUMENTOS DE ENTRADA',
            'COORDENAÇÃO DE INSTRUMENTOS DE SAIDA',
            'COORDENAÇÃO DE RECURSOS FEDERAIS',
            'COORDENAÇÃO DE ACOMPANHAMENTO DE EXECUCAO DE RESOLUCOES'
        ]
    },
    'ASSESSORIA DE COMUNICACAO SOCIAL': {'inferiores': [], 'informais': []},
    'ASSESSORIA DE PARCERIAS': {'inferiores': [], 'informais': []},
    'ASSESSORIA DE TECNOLOGIA E INFORMACAO': {'inferiores': [], 'informais': []},
    'ASSESSORIA ESTRATEGICA': {'inferiores': [], 'informais': []},
    'ASSESSORIA JURIDICA': {'inferiores': [], 'informais': []},
    'AUDITORIA DO SUS-MG': {'inferiores': [], 'informais': []},
    'CONTROLADORIA SETORIAL': {'inferiores': [], 'informais': []},
    'GABINETE': {'inferiores': [], 'informais': []},
    'SUBSECRETARIA DE ACESSO A SERVICOS DE SAUDE': {'inferiores': [], 'informais': []},
    'SUBSECRETARIA DE GESTAO E FINANCAS': {'inferiores': [], 'informais': []},
    'SUBSECRETARIA DE REDES DE ATENCAO A SAUDE': {'inferiores': [], 'informais': []},
    'SUBSECRETARIA DE REGIONALIZACAO': {'inferiores': [], 'informais': []},
    'SUBSECRETARIA DE VIGILANCIA EM SAUDE': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE ASSISTENCIA FARMACEUTICA': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE ATENCAO ESPECIALIZADA': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE ATENCAO PRIMARIA': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE CONTRATACAO E PROCESSAMENTO DE SERVICOS DE SAUDE': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE GESTAO E DESENVOLVIMENTO DE PESSOAS': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE INFRAESTRUTURA, LOGISTICA E CONTRATACOES': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE INTEGRACAO REGIONAL': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE JUDICIALIZACAO DA SAUDE': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE POLITICAS DE ATENCAO HOSPITALAR': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE REGULACAO DO ACESSO': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE VIGILANCIA EPIDEMIOLOGICA': {'inferiores': [], 'informais': []},
    'SUPERINTENDENCIA DE VIGILANCIA SANITARIA': {'inferiores': [], 'informais': []},
}


@app.before_request
def log_request():
    log_line = f"DEBUG request: {request.method} {request.path} {request.headers.get('Content-Type')}\n"
    with open('request_debug.log', 'a', encoding='utf-8') as f:
        f.write(log_line)


@app.route('/route-debug')
def route_debug():
    return {
        'routes': [
            {'rule': rule.rule, 'methods': sorted(rule.methods)}
            for rule in app.url_map.iter_rules()
        ]
    }


def _normalize_header(value):
    if value is None:
        return ''
    header = str(value).strip().lower()
    header = header.replace('\r', ' ').replace('\n', ' ').replace('_', ' ').replace('-', ' ').replace('/', ' ')
    header = ' '.join(header.split())
    return header


def _map_header(value):
    header = _normalize_header(value)
    if header in {'setor', 'setor nome', 'setor_nome'}:
        return 'setor_nome'
    if header in {'produto', 'produto nome', 'product'}:
        return 'produto'
    if header in {'atividade', 'atividades', 'atividade descricao', 'atividade descrição'}:
        return 'atividades'
    if header in {'mao de obra', 'mão de obra', 'mao de obra'}:
        return 'executor'
    if header == 'tempo':
        return 'tempo'
    if header == 'volume':
        return 'volume'
    if header in {'frequencia', 'frequência'}:
        return 'frequencia'
    if header in {'carga mes', 'carga mês', 'carga / mes', 'carga / mês'}:
        return 'cargaMes'
    if header in {'carga ano', 'carga / ano'}:
        return 'cargaAno'
    return None


def normalizar_carga_horaria(value):
    """Convert spreadsheet duration text to total hours in HH:MM format."""
    if value is None or value == '':
        return ''

    texto = str(value).strip()
    match = re.fullmatch(
        r'(?:(\d+)\s+days?,\s*)?(\d+):(\d{2})(?::(\d{2}))?',
        texto,
        re.IGNORECASE
    )
    if not match:
        return texto

    dias = int(match.group(1) or 0)
    horas = int(match.group(2))
    minutos = int(match.group(3))
    segundos = int(match.group(4) or 0)
    total_minutos = dias * 24 * 60 + horas * 60 + minutos + round(segundos / 60)
    total_horas, minutos = divmod(total_minutos, 60)
    return f'{total_horas:02d}:{minutos:02d}'


def _parse_planilha_cards(file_storage):
    if load_workbook is None:
        raise RuntimeError('Biblioteca openpyxl não disponível.')

    try:
        workbook = load_workbook(filename=file_storage, data_only=True)
        print(f"Planilha carregada. Abas: {workbook.sheetnames}")
    except Exception as e:
        print(f"Erro ao abrir planilha: {e}")
        return []

    # Tentar usar a aba "DRH" ou a primeira aba ativa
    if "DRH" in workbook.sheetnames:
        sheet = workbook["DRH"]
        print("Usando aba 'DRH'")
    else:
        sheet = workbook.active
        print(f"Usando aba ativa: {sheet.title if sheet else 'Nenhuma'}")

    if sheet is None:
        print("Nenhuma aba encontrada")
        return []

    rows = list(sheet.iter_rows(values_only=True))
    print(f"Total de linhas na planilha: {len(rows)}")
    
    if not rows or len(rows) < 3:
        print("Planilha vazia ou com menos de 3 linhas")
        return []

    # Mostra as primeiras linhas para debug
    print("Primeiras 5 linhas:")
    for i, row in enumerate(rows[:5]):
        if row:
            print(f"Linha {i}: {row[:6]}...")

    # Encontrar o cabeçalho
    header_row_index = None
    possible_headers = ['unidade superior', 'unidade inferior', 'produtos', 'atividades', 'comentários', 'tempo unitário padrão', 'demanda volume', 'frequência']
    
    for i, row in enumerate(rows):
        if not row:
            continue
        row_str = ' '.join([str(cell).lower().strip() if cell else '' for cell in row])
        match_count = sum(1 for header in possible_headers if header in row_str)
        if match_count >= 3:
            header_row_index = i
            print(f"Cabeçalho encontrado na linha {i} com {match_count} correspondências")
            break

    if header_row_index is None:
        header_row_index = 1 if len(rows) > 1 else 0
        print(f"Usando linha {header_row_index} como cabeçalho (fallback)")

    headers = [str(h).strip() if h else '' for h in rows[header_row_index]]
    print(f"Cabeçalhos: {headers[:10]}...")

    # Mapeamento explícito das colunas
    col_map = {}
    for idx, header in enumerate(headers):
        header_lower = header.lower().strip()
        if 'unidade superior' in header_lower or 'superior' in header_lower:
            col_map['setor_superior'] = idx
        elif 'unidade inferior' in header_lower or 'inferior' in header_lower:
            col_map['setor_inferior'] = idx
        elif 'produtos' in header_lower or 'produto' in header_lower:
            col_map['produto'] = idx
        elif 'atividades' in header_lower or 'atividade' in header_lower:
            col_map['atividades'] = idx
        elif 'comentários' in header_lower or 'comentario' in header_lower or 'obs' in header_lower:
            col_map['comentarios'] = idx
        elif 'tempo unitário' in header_lower or 'tempo' in header_lower:
            col_map['tempo'] = idx
        elif 'demanda volume' in header_lower or 'volume' in header_lower:
            col_map['volume'] = idx
        elif 'frequência' in header_lower or 'frequencia' in header_lower:
            col_map['frequencia'] = idx
        elif 'carga horária total / mês' in header_lower or 'carga/mês' in header_lower or 'carga mes' in header_lower:
            col_map['cargaMes'] = idx
        elif 'carga horária total / ano' in header_lower or 'carga/ano' in header_lower or 'carga ano' in header_lower:
            col_map['cargaAno'] = idx
        elif 'ensino superior' in header_lower:
            col_map['ensino_superior'] = idx
        elif 'ensino médio' in header_lower or 'ensino medio' in header_lower:
            col_map['ensino_medio'] = idx
        elif 'estagiário' in header_lower or 'estagiario' in header_lower:
            col_map['estagiario'] = idx

    print(f"Colunas mapeadas: {col_map}")

    # Se não encontrou mapeamento, usa fallback por posição
    if not col_map:
        col_map = {
            'setor_superior': 1,
            'setor_inferior': 2,
            'produto': 3,
            'atividades': 4,
            'comentarios': 5,
            'tempo': 6,
            'volume': 7,
            'frequencia': 8,
            'cargaMes': 9,
            'cargaAno': 10,
            'ensino_superior': 11,
            'ensino_medio': 12,
            'estagiario': 13
        }
        print(f"Usando fallback posicional: {col_map}")

    cards = []
    for row_idx in range(header_row_index + 1, len(rows)):
        row = rows[row_idx]
        if not row or not any(cell is not None and str(cell).strip() for cell in row):
            continue

        # Pula linhas que começam com "OK" ou são apenas marcadores
        first_cell = str(row[0]).strip().lower() if row and row[0] else ''
        if first_cell in ['ok', 'x', '']:
            has_data = False
            for key in ['setor_superior', 'setor_inferior', 'produto', 'atividades']:
                if key in col_map and col_map[key] < len(row) and row[col_map[key]]:
                    has_data = True
                    break
            if not has_data:
                continue

        card = {}
        
        for key, idx in col_map.items():
            if idx < len(row) and row[idx] is not None:
                value = str(row[idx]).strip()
                if value:
                    if key in {'cargaMes', 'cargaAno'}:
                        value = normalizar_carga_horaria(value)
                    card[key] = value

        # Se não tem dados, pula
        if not card.get('produto') and not card.get('atividades'):
            continue

        # Combina setor_superior e setor_inferior
        setor_superior = card.get('setor_superior', '')
        setor_inferior = card.get('setor_inferior', '')
        if setor_superior and setor_inferior:
            card['setor_nome'] = f"{setor_superior} > {setor_inferior}"
        elif setor_superior:
            card['setor_nome'] = setor_superior
        elif setor_inferior:
            card['setor_nome'] = setor_inferior
        else:
            card['setor_nome'] = card.get('produto', '')

        # Remove campos que não queremos no card final
        card.pop('setor_superior', None)
        card.pop('setor_inferior', None)
        
        # Adiciona campos extras da planilha
        extra_fields = {}
        for idx, cell in enumerate(row):
            if idx not in col_map.values() and cell is not None and str(cell).strip():
                header = headers[idx] if idx < len(headers) else f"Coluna_{idx+1}"
                extra_fields[header] = str(cell).strip()
        card['campos_planilha'] = extra_fields

        cards.append(card)

    print(f"Total de cards criados: {len(cards)}")
    if cards:
        print(f"Exemplo do primeiro card: {cards[0]}")

    return cards


def compute_cargas(tempo, volume, frequencia):
    """Compute cargaMes and cargaAno as HH:MM strings from tempo, volume and frequencia."""
    minutos_por_item = None
    
    if tempo is None or tempo == '':
        minutos_por_item = None
    else:
        try:
            s = str(tempo).strip()
            parts = s.split(':')
            if len(parts) == 1:
                minutos_por_item = int(parts[0])
            elif len(parts) == 2:
                horas = int(parts[0])
                minutos = int(parts[1])
                minutos_por_item = horas * 60 + minutos
            elif len(parts) >= 3:
                horas = int(parts[0])
                minutos = int(parts[1])
                segundos = int(parts[2])
                minutos_por_item = horas * 60 + minutos + round(segundos / 60)
        except Exception:
            minutos_por_item = None

    vol = 1
    try:
        if volume is None or volume == '':
            vol = 1
        else:
            vol = int(volume)
            if vol < 0:
                vol = 1
    except Exception:
        vol = 1

    freq = (frequencia or '').strip().lower()
    fatores = {
        'diaria': 22, 'diária': 22, 'diário': 22, 'diario': 22,
        'semanal': 4,
        'quinzenal': 2,
        'mensal': 1,
        'bimestral': 0.5,
        'trimestral': 1/3,
        'quadrimestral': 0.25,
        'semestral': 1/6,
        'anual': 1/12, 'anualmente': 1/12
    }
    fator_mes = fatores.get(freq, None)
    
    if fator_mes is None:
        if 'dia' in freq:
            fator_mes = 22
        elif 'semana' in freq:
            fator_mes = 4
        elif 'quinzen' in freq:
            fator_mes = 2
        elif 'mens' in freq:
            fator_mes = 1
        elif 'bimes' in freq:
            fator_mes = 0.5
        elif 'trimes' in freq:
            fator_mes = 1/3
        elif 'semest' in freq:
            fator_mes = 1/6
        elif 'ano' in freq:
            fator_mes = 1/12

    if minutos_por_item is None or fator_mes is None:
        return ('', '')

    total_min_mes = minutos_por_item * vol * fator_mes
    total_min_ano = total_min_mes * 12

    def to_hhmm(total_min):
        total_min = int(round(total_min))
        h, m = divmod(total_min, 60)
        return f"{h:02d}:{m:02d}"

    return (to_hhmm(total_min_mes), to_hhmm(total_min_ano))


@app.route('/')
def index():
    return redirect('/login')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        session.clear()
        usuario = request.form.get('usuario', '').strip()
        senha = request.form.get('senha', '').strip()
        ensure_default_admin_user()

        # Contas locais entram sem depender da rede corporativa
        try:
            conn = sqlite3.connect(DATABASE_PATH)
            cursor = conn.cursor()
            usuario_columns = {
                column[1] for column in cursor.execute('PRAGMA table_info(usuarios)').fetchall()
            }
            if 'perfil' not in usuario_columns:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN perfil TEXT DEFAULT 'consulta'")
            cursor.execute(
                "UPDATE usuarios SET perfil = 'admin' WHERE usuario IN ('admin', 'admin.teste@exemplo.com')"
            )
            cursor.execute(
                'SELECT usuario, perfil FROM usuarios WHERE usuario = ? AND senha = ?',
                (usuario, senha)
            )
            usuario_local = cursor.fetchone()
            conn.close()
        except sqlite3.Error as e:
            print(f'Erro ao autenticar usuário local: {e}')
            usuario_local = None

        if usuario_local:
            session['usuario'] = usuario
            session['perfil'] = normalizar_perfil(usuario_local[1])
            session['nome_usuario'] = usuario
            return redirect('/menu')

        # Tenta autenticação AD
        ldap_conn = autenticar_ad(usuario, senha)

        if ldap_conn:
            grupos = obter_grupos_ad(ldap_conn, usuario)
            perfil = obter_perfil(grupos)

            print("GRUPOS AD:", grupos)
            print("PERFIL AD:", perfil)

            if perfil:
                session['usuario'] = usuario
                session['perfil'] = normalizar_perfil(perfil)
                session['nome_usuario'] = usuario
                print("PERFIL SALVO:", session['perfil'])
                return redirect('/menu')

            return render_template('login.html', error='Usuário sem grupo autorizado')

        return render_template('login.html', error='Credenciais inválidas')

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')


@app.route('/esqueceu-senha')
def esqueceu_senha():
    return render_template(
        'redefinir_senha.html',
        mensagem='Você precisa alterar sua senha do Email com a TI da SES'
    )


@app.route('/cadastrar')
def cadastrar():
    return render_template('cadastrar.html', mensagem=True)


@app.route('/menu')
@require_login
def menu():
    perfil = normalizar_perfil(session.get('perfil'))
    return render_template('menu.html', perfil=perfil, usuario=session.get('usuario'))


@app.route('/setor', methods=['GET', 'POST'])
@require_login
def setor():
    if request.method == 'POST':
        print("=== DADOS RECEBIDOS POST ===")
        print(request.form)
        print("=== DADOS RECEBIDOS POST ===")
        
        superior = request.form.get('superior', '').strip()
        inferior = request.form.get('inferior', '').strip()
        
        print(f"superior: '{superior}'")
        print(f"inferior: '{inferior}'")
        
        if not superior:
            flash('Por favor, selecione uma Superintendência.', 'error')
            return redirect('/setor')
        
        if not inferior or inferior == '':
            flash('Por favor, selecione uma Diretoria/Unidade.', 'error')
            return redirect('/setor')
        
        setor_nome = f"{superior} > {inferior}"
        session['setor_selecionado'] = {
            'superior': superior,
            'inferior': inferior,
            'informal': '',
            'nome': setor_nome
        }
        
        flash(f'Setor selecionado: {setor_nome}', 'success')
        return redirect('/atividades')

    # GET - Mostrar formulário
    superiores = list(DEFAULT_UNIDADES_DATA.keys())
    unidades_json = json.dumps(DEFAULT_UNIDADES_DATA, ensure_ascii=False)
    
    # Criar lista de fallback com inferiores
    inferiores_fallback_list = ['-']
    
    for key, value in DEFAULT_UNIDADES_DATA.items():
        if value.get('inferiores'):
            inferiores_fallback_list.extend(value['inferiores'])
    
    if len(inferiores_fallback_list) <= 1:
        inferiores_fallback_list = [
            'DIRETORIA DE ESTRUTURAÇÃO E FINANCIAMENTO DA ATENÇÃO PRIMÁRIA EM SAÚDE',
            'DIRETORIA DE GESTÃO DA INTEGRALIDADE DO CUIDADO',
            'DIRETORIA DE POLÍTICAS DE ATENÇÃO PRIMÁRIA EM SAÚDE',
            'DIRETORIA DE PROMOÇÃO DA SAÚDE E POLÍTICAS DE EQUIDADE',
            'SUPERINTENDÊNCIA DE ATENÇÃO PRIMÁRIA',
            'ASSESSORIA ESTRATÉGICA',
            'DIRETORIA DE INFRAESTRUTURA FÍSICA E ENGENHARIA',
            'SUPERINTENDÊNCIA DE INFRAESTRUTURA, LOGÍSTICA E CONTRATAÇÕES',
            'DIRETORIA DE COMPRAS E CONTRATOS',
            'DIRETORIA DE LOGÍSTICA',
            'DIRETORIA DE PATRIMÔNIO'
        ]
    
    inferiores_fallback_list = list(dict.fromkeys(inferiores_fallback_list))
    
    if not inferiores_fallback_list:
        inferiores_fallback_list = ['-']
    
    inferiores_fallback = json.dumps(inferiores_fallback_list, ensure_ascii=False)
    
    # Lista de informais
    informais_fallback_list = [
        'COORDENAÇÃO DE ACOMPANHAMENTO DAS PRESTAÇÕES DE CONTAS DAS REGIÕES',
        'COORDENAÇÃO DE ANÁLISE FINANCEIRA',
        'COORDENAÇÃO DE CONTABILIDADE',
        'COORDENAÇÃO DE ACOMPANHAMENTO DE DESPESAS',
        'COORDENAÇÃO DE EMPENHO E LIQUIDAÇÃO',
        'COORDENAÇÃO DE EXECUÇÃO DE DESPESA',
        'COORDENAÇÃO DE EMENDAS E MONITORAMENTO DE RECURSOS FEDERAIS',
        'COORDENAÇÃO DE FORMALIZAÇÃO DE CONVÊNIOS',
        'COORDENAÇÃO DE FORMALIZAÇÃO DE EMENDAS ESTADUAIS',
        'COORDENAÇÃO DE MONITORAMENTO FINANCEIRO E ORÇAMENTÁRIO DE RESOLUÇÕES',
        'COORDENAÇÃO DE EXECUÇÃO ORÇAMENTÁRIA',
        'COORDENAÇÃO DE PLANEJAMENTO ORÇAMENTÁRIO',
        'NÚCLEO DE ECONOMIA DA SAÚDE',
        'COORDENAÇÃO DE ACOMPANHAMENTO E RESPONSABILIZAÇÃO DE CONVÊNIOS',
        'COORDENAÇÃO DE INSTRUMENTOS DE ENTRADA',
        'COORDENAÇÃO DE INSTRUMENTOS DE SAÍDA',
        'COORDENAÇÃO DE RECURSOS FEDERAIS',
        'COORDENAÇÃO DE ACOMPANHAMENTO DE EXECUÇÃO DE RESOLUÇÕES'
    ]
    informais_fallback = json.dumps(informais_fallback_list, ensure_ascii=False)
    
    print(f"Superiores: {len(superiores)}")
    print(f"Inferiores fallback: {len(inferiores_fallback_list)}")
    
    return render_template('setor.html', 
                          superiores=superiores, 
                          unidades_json=unidades_json, 
                          inferiores_fallback=inferiores_fallback, 
                          informais_fallback=informais_fallback)


@app.route('/dashboard', methods=['GET', 'POST'])
@require_login
def dashboard():
    if request.method == 'POST':
        setor = request.form['setor']
        info = request.form['info']
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO setores (nome, informacao) VALUES (%s, %s)", (setor, info))
        conn.commit()
        conn.close()
        return redirect('/atividades')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM setores ORDER BY timestamp DESC")
    dados = cursor.fetchall()
    selecionado = session.get('setor_selecionado', {})
    conn.close()
    return render_template('dashboard.html', dados=dados, selecionado=selecionado)


@app.route('/consultar')
@require_login
def consultar():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, setor_nome, produto, atividades, comentarios, timestamp FROM atividades ORDER BY timestamp DESC")
    atividades = cursor.fetchall()
    conn.close()
    return render_template('consultar.html', atividades=atividades)


@app.route('/excluir_atividade/<path:atividade_id>', methods=['POST'])
@require_login
def excluir_atividade(atividade_id):
    current_user = session.get('usuario', '')
    user_perfil = normalizar_perfil(session.get('perfil'))
    
    # Verificar se é ID da planilha (sessão)
    if isinstance(atividade_id, str) and atividade_id.startswith('p_'):
        planilha_itens = session.get('planilha_atividades', [])
        try:
            idx = int(atividade_id.replace('p_', ''))
            if 0 <= idx < len(planilha_itens):
                planilha_itens.pop(idx)
                session['planilha_atividades'] = planilha_itens
                flash('Atividade da planilha removida com sucesso.', 'success')
            else:
                flash('Atividade da planilha não encontrada.', 'warning')
        except ValueError:
            flash('ID inválido.', 'error')
        return redirect('/revisar_atividades')
    
    try:
        atividade_id_int = int(atividade_id)
        conn = get_db_connection()
        cursor = conn.cursor()
        if user_perfil == 'admin':
            cursor.execute('DELETE FROM atividades WHERE id = %s', (atividade_id_int,))
        else:
            cursor.execute(
                'DELETE FROM atividades WHERE id = %s AND usuario_id = %s',
                (atividade_id_int, current_user)
            )
        deleted = cursor.rowcount
        conn.commit()
        conn.close()

        if deleted:
            flash('Atividade excluída com sucesso.', 'success')
        elif user_perfil != 'admin':
            flash('Você só pode excluir atividades criadas por você.', 'error')
        else:
            flash('Atividade não encontrada.', 'warning')
    except ValueError:
        flash('ID inválido.', 'error')

    return redirect('/revisar_atividades')


@app.route('/excluir-todas-atividades', methods=['POST'])
@require_login
def excluir_todas_atividades():
    current_user = session.get('usuario', '')
    user_perfil = normalizar_perfil(session.get('perfil'))
    conn = get_db_connection()
    cursor = conn.cursor()
    if user_perfil == 'admin':
        cursor.execute('DELETE FROM atividades')
        message = 'Todas as atividades foram excluídas.'
    else:
        cursor.execute('DELETE FROM atividades WHERE usuario_id = %s', (current_user,))
        message = 'Todos os seus cards foram excluídos.'
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    flash(f'{message} ({deleted} card(s)).', 'success')
    return redirect('/revisar_atividades')


@app.route('/editar_atividade/<path:atividade_id>', methods=['POST'])
@require_login
def editar_atividade(atividade_id):
    produto = request.form.get('produto', '')
    setor_nome = request.form.get('setor_nome', '')
    atividades = request.form.get('atividades', '')
    comentarios = request.form.get('comentarios', '')
    
    if isinstance(atividade_id, str) and atividade_id.startswith('p_'):
        planilha_itens = session.get('planilha_atividades', [])
        try:
            idx = int(atividade_id.replace('p_', ''))
            if 0 <= idx < len(planilha_itens):
                planilha_itens[idx]['setor_nome'] = setor_nome
                planilha_itens[idx]['produto'] = produto
                planilha_itens[idx]['atividades'] = atividades
                planilha_itens[idx]['comentarios'] = comentarios
                session['planilha_atividades'] = planilha_itens
                flash('Atividade da planilha atualizada com sucesso.', 'success')
            else:
                flash('Atividade da planilha não encontrada.', 'warning')
        except ValueError:
            flash('ID inválido.', 'error')
        return redirect('/revisar_atividades')
    
    try:
        atividade_id_int = int(atividade_id)
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            UPDATE atividades
            SET setor_nome=%s,
                produto=%s,
                atividades=%s,
                comentarios=%s
            WHERE id=%s
        """, (setor_nome, produto, atividades, comentarios, atividade_id_int))

        conn.commit()
        conn.close()
        flash('Atividade atualizada com sucesso.', 'success')
    except ValueError:
        flash('ID inválido.', 'error')

    return redirect('/revisar_atividades')


@app.route('/salvar-atividade/<int:atividade_id>', methods=['POST'])
@require_login
def salvar_atividade(atividade_id):
    current_user = session.get('usuario', '')
    user_perfil = normalizar_perfil(session.get('perfil'))
    
    # Verificar permissão: admin, criador ou usuário autorizado podem editar
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT usuario_id, allowed_users FROM atividades WHERE id = %s', (atividade_id,))
    result = cursor.fetchone()
    conn.close()
    
    if not result:
        flash('Atividade não encontrada.', 'error')
        return redirect('/revisar_atividades')
    
    criador = result[0]
    allowed_users = result[1] or ''
    allowed_list = [u.strip() for u in allowed_users.split(',') if u.strip()]
    
    # Verifica permissão
    pode_editar = False
    if user_perfil == 'admin':
        pode_editar = True
    elif criador == current_user:
        pode_editar = True
    elif current_user in allowed_list:
        pode_editar = True
    
    if not pode_editar:
        flash('Você não tem permissão para editar esta atividade.', 'error')
        return redirect('/revisar_atividades')
    
    produto = request.form.get('produto', '')
    setor_nome = request.form.get('setor_nome', '')
    executor = request.form.get('executor', '')
    tempo = request.form.get('tempo', '')
    volume = request.form.get('volume', '')
    frequencia = request.form.get('frequencia', '')
    cargaMes = request.form.get('cargaMes', '')
    cargaAno = request.form.get('cargaAno', '')
    atividades_txt = request.form.get('atividades', '')
    comentarios = request.form.get('comentarios', '')
    allowed_users_raw = request.form.getlist('allowed_users')
    
    if isinstance(allowed_users_raw, list):
        allowed_users = ','.join([u.strip() for u in allowed_users_raw if u and u.strip()])
    else:
        allowed_users = allowed_users_raw or ''

    # compute cargas
    try:
        carga_mes_calc, carga_ano_calc = compute_cargas(tempo, volume, frequencia)
        if carga_mes_calc:
            cargaMes = carga_mes_calc
        if carga_ano_calc:
            cargaAno = carga_ano_calc
    except Exception:
        pass

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''UPDATE atividades 
                      SET produto=%s, setor_nome=%s, executor=%s, tempo=%s, volume=%s, 
                          frequencia=%s, cargaMes=%s, cargaAno=%s, atividades=%s, 
                          comentarios=%s, allowed_users=%s 
                      WHERE id=%s''',
                   (produto, setor_nome, executor, tempo, volume, frequencia, 
                    cargaMes, cargaAno, atividades_txt, comentarios, allowed_users, atividade_id))
    conn.commit()
    conn.close()

    flash('Atividade atualizada com sucesso.', 'success')
    return redirect(f'/revisar_atividades#atividade-{atividade_id}')


@app.route('/autorizar-atividades', methods=['POST'])
@require_login
def autorizar_atividades():
    if not usuario_eh_admin():
        flash('Apenas administradores podem aplicar permissões em massa.', 'error')
        return redirect('/revisar_atividades')

    atividade_ids = request.form.getlist('atividade_ids')
    allowed_users = ','.join(
        usuario.strip()
        for usuario in request.form.get('allowed_users', '').replace('\n', ',').replace(';', ',').split(',')
        if usuario.strip()
    )

    conn = get_db_connection()
    cursor = conn.cursor()
    if request.form.get('scope') == 'all':
        cursor.execute('UPDATE atividades SET allowed_users = %s', (allowed_users,))
        updated_count = cursor.rowcount
        redirect_target = '/revisar_atividades'
    else:
        valid_ids = []
        for atividade_id in atividade_ids:
            try:
                valid_ids.append(int(atividade_id))
            except (TypeError, ValueError):
                continue

        updated_count = 0
        for atividade_id in valid_ids:
            cursor.execute(
                'UPDATE atividades SET allowed_users = %s WHERE id = %s',
                (allowed_users, atividade_id)
            )
            updated_count += cursor.rowcount
        redirect_target = '/revisar_atividades'

    conn.commit()
    conn.close()
    flash(f'Permissão aplicada em {updated_count} card(s).', 'success')
    return redirect(redirect_target)


@app.route('/revisar_atividades', methods=['GET', 'POST'])
@require_login
def revisar_atividades():
    print('DEBUG revisar_atividades', request.method, request.path)
    current_user = session.get('usuario', '')
    user_perfil = normalizar_perfil(session.get('perfil'))
    filtro_usuario = request.args.get('usuario_filtro', '').strip() if request.method == 'GET' else ''
    palavra_filtro = request.args.get('palavra_filtro', '').strip() if request.method == 'GET' else ''
    card_filtro = request.args.get('card_filtro', '').strip() if request.method == 'GET' else ''

    if request.method == 'POST':
        arquivo = request.files.get('planilha')
        if not arquivo or arquivo.filename == '':
            flash('Nenhuma planilha selecionada.', 'error')
            return redirect('/revisar_atividades')

        if load_workbook is None:
            flash('A biblioteca OpenPyXL não está disponível.', 'error')
            return redirect('/revisar_atividades')

        try:
            planilha_atividades = _parse_planilha_cards(arquivo)
            if planilha_atividades:
                conn = get_db_connection()
                cursor = conn.cursor()
                count = 0
                for card in planilha_atividades:
                    # Calcula cargas se não estiverem presentes
                    cargaMes = card.get('cargaMes', '')
                    cargaAno = card.get('cargaAno', '')
                    if (not cargaMes or not cargaAno) and card.get('tempo') and card.get('volume') and card.get('frequencia'):
                        try:
                            cm, ca = compute_cargas(card.get('tempo', ''), card.get('volume', ''), card.get('frequencia', ''))
                            if cm:
                                cargaMes = cm
                            if ca:
                                cargaAno = ca
                        except Exception as e:
                            print(f"Erro ao calcular cargas: {e}")
                    
                    cursor.execute("""
                        INSERT INTO atividades (setor_nome, produto, atividades, comentarios, 
                            executor, tempo, volume, frequencia, cargaMes, cargaAno, usuario_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        card.get('setor_nome', ''),
                        card.get('produto', ''),
                        card.get('atividades', ''),
                        card.get('comentarios', ''),
                        card.get('executor', ''),
                        card.get('tempo', ''),
                        card.get('volume', ''),
                        card.get('frequencia', ''),
                        cargaMes,
                        cargaAno,
                        current_user
                    ))
                    count += 1
                conn.commit()
                conn.close()
                flash(f'{count} atividades importadas da planilha com sucesso!', 'success')
            else:
                flash('Nenhum registro encontrado na planilha.', 'warning')
        except Exception as e:
            flash(f'Erro ao processar a planilha: {str(e)}', 'error')
            print(f"Erro detalhado: {e}")
        return redirect('/revisar_atividades')

    # GET - Buscar atividades com filtro de permissão
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # ADMIN vê TODAS as atividades
        if user_perfil == 'admin':
            cursor.execute("""
                SELECT id, setor_nome, produto, atividades, comentarios, timestamp, 
                       executor, tempo, volume, frequencia, cargaMes, cargaAno, usuario_id, allowed_users 
                FROM atividades 
                ORDER BY id DESC
            """)
        else:
            # Usuário comum: vê apenas atividades onde:
            # 1. Ele é o criador (usuario_id = current_user)
            # 2. Ou está na lista de allowed_users
            cursor.execute("""
                SELECT id, setor_nome, produto, atividades, comentarios, timestamp, 
                       executor, tempo, volume, frequencia, cargaMes, cargaAno, usuario_id, allowed_users 
                FROM atividades 
                WHERE usuario_id = %s
                   OR (allowed_users IS NOT NULL AND allowed_users != '' AND (
                       allowed_users = %s 
                       OR allowed_users LIKE %s 
                       OR allowed_users LIKE %s 
                       OR allowed_users LIKE %s
                   ))
                ORDER BY id DESC
            """, (
                current_user,
                current_user,
                f'{current_user},%',
                f'%,{current_user}',
                f'%,{current_user},%'
            ))
        
        atividades_db = cursor.fetchall()
        conn.close()
    except Exception as e:
        print(f'Erro ao buscar atividades: {e}')
        atividades_db = []
    
    atividades_convertidas = []
    for a in atividades_db:
        if isinstance(a, (tuple, list)) and len(a) >= 6:
            # Verifica se o usuário atual está na lista de allowed_users
            allowed_users = str(a[13]) if len(a) > 13 and a[13] is not None else ''
            allowed_list = [u.strip() for u in allowed_users.split(',') if u.strip()]
            
            # Verifica se o usuário é o criador ou está na lista de autorizados
            usuario_id = str(a[12]) if len(a) > 12 and a[12] is not None else ''
            is_creator = usuario_id == current_user
            is_allowed = current_user in allowed_list
            
            atividade_dict = {
                'id': a[0],
                'setor_nome': str(a[1]) if a[1] is not None else '',
                'produto': str(a[2]) if a[2] is not None else '',
                'atividades': str(a[3]) if a[3] is not None else '',
                'comentarios': str(a[4]) if a[4] is not None else '',
                'timestamp': str(a[5]) if a[5] is not None else '',
                'fonte': 'banco',
                'pode_editar': False,
                'pode_excluir': False,
                'is_creator': is_creator,
                'is_allowed': is_allowed,
                'usuario_id': usuario_id,
                'allowed_users': allowed_users
            }
            if len(a) > 6:
                atividade_dict['executor'] = str(a[6]) if a[6] is not None else ''
            if len(a) > 7:
                atividade_dict['tempo'] = str(a[7]) if a[7] is not None else ''
            if len(a) > 8:
                atividade_dict['volume'] = str(a[8]) if a[8] is not None else ''
            if len(a) > 9:
                atividade_dict['frequencia'] = str(a[9]) if a[9] is not None else ''
            if len(a) > 10:
                atividade_dict['cargaMes'] = normalizar_carga_horaria(a[10])
            if len(a) > 11:
                atividade_dict['cargaAno'] = normalizar_carga_horaria(a[11])
            
            # Permissões:
            # - Admin: edita e exclui tudo
            # - Criador ou usuário autorizado: edita, mas NÃO exclui
            if user_perfil == 'admin':
                atividade_dict['pode_editar'] = True
                atividade_dict['pode_excluir'] = True
            elif is_creator or is_allowed:
                atividade_dict['pode_editar'] = True
                atividade_dict['pode_excluir'] = False
            else:
                atividade_dict['pode_editar'] = False
                atividade_dict['pode_excluir'] = False
            
            atividades_convertidas.append(atividade_dict)
    
    # Buscar lista de usuários
    usuarios = []
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT usuario FROM usuarios ORDER BY usuario')
        usuarios = [row[0] for row in cursor.fetchall()]
        conn.close()
    except Exception as e:
        print(f'Erro ao buscar usuários: {e}')
    
    if filtro_usuario:
        atividades_convertidas = [
            atividade for atividade in atividades_convertidas
            if filtro_usuario.casefold() in str(atividade.get('usuario_id', '')).casefold()
        ]

    if palavra_filtro:
        termo = palavra_filtro.casefold()
        atividades_convertidas = [
            atividade for atividade in atividades_convertidas
            if termo in str(atividade.get('atividades', '')).casefold()
            or termo in str(atividade.get('produto', '')).casefold()
            or termo in str(atividade.get('comentarios', '')).casefold()
            or termo in str(atividade.get('setor_nome', '')).casefold()
        ]

    for idx, atividade in enumerate(atividades_convertidas, start=1):
        atividade['card_number'] = idx

    if card_filtro:
        card_numero = str(card_filtro).strip().lower()
        card_numero = card_numero.replace('card ', '').replace('card', '').strip()
        atividades_convertidas = [
            atividade for atividade in atividades_convertidas
            if card_numero == str(atividade.get('id', '')).strip().lower()
            or card_numero == str(atividade.get('card_number', '')).strip().lower()
            or card_numero in str(atividade.get('id', '')).strip().lower()
            or card_numero in str(atividade.get('card_number', '')).strip().lower()
        ]

    return render_template('revisar_atividades.html', 
                          atividades=atividades_convertidas,
                          current_user=current_user,
                          user_perfil=user_perfil,
                          usuarios=usuarios,
                          filtro_usuario=filtro_usuario,
                          palavra_filtro=palavra_filtro,
                          card_filtro=card_filtro)


@app.route('/atividades', methods=['GET', 'POST'])
@require_login
def atividades():
    if request.method == 'POST':
        produto = request.form['produto']
        atividades_txt = request.form['atividades']
        comentarios = request.form.get('comentarios', '')
        
        setor_selecionado = session.get('setor_selecionado', {})
        setor_nome = setor_selecionado.get('nome', 'Não definido')
        
        session['atividade_data'] = {
            'setor_nome': setor_nome,
            'produto': produto,
            'atividades': atividades_txt,
            'comentarios': comentarios
        }
        atividades_lista = [item.strip() for item in atividades_txt.splitlines() if item.strip()]
        session['atividades_disponiveis'] = atividades_lista
        session['atividade_selecionada'] = 0
        session['atividades_processadas'] = []
        return redirect('/demanda')

    atividade_data = session.get('atividade_data', {})
    atividades_salvas = session.get('atividades_disponiveis', [])
    if not atividades_salvas:
        atividades_salvas = [
            item.strip()
            for item in str(atividade_data.get('atividades', '')).splitlines()
            if item.strip()
        ]

    return render_template(
        'atividades.html',
        produto=atividade_data.get('produto', ''),
        comentarios=atividade_data.get('comentarios', ''),
        atividades_salvas=atividades_salvas
    )


@app.route('/selecionar-atividade', methods=['GET', 'POST'])
@require_login
def selecionar_atividade():
    atividades_disponiveis = session.get('atividades_disponiveis', [])
    if not atividades_disponiveis:
        return redirect('/atividades')

    if request.method == 'POST':
        try:
            indice = int(request.form.get('atividade_index', ''))
        except ValueError:
            indice = -1

        if indice < 0 or indice >= len(atividades_disponiveis):
            return render_template(
                'selecionar_atividade.html',
                atividades=atividades_disponiveis,
                produto=session.get('atividade_data', {}).get('produto', ''),
                error='Selecione uma atividade válida.'
            ), 400

        atividade_data = session.get('atividade_data', {})
        atividade_data['atividades'] = atividades_disponiveis[indice]
        session['atividade_data'] = atividade_data
        session['atividade_selecionada'] = indice
        return redirect('/demanda')

    return render_template(
        'selecionar_atividade.html',
        atividades=atividades_disponiveis,
        produto=session.get('atividade_data', {}).get('produto', ''),
        error=None
    )


@app.route('/demanda', methods=['GET', 'POST'])
@require_login
def demanda():
    if request.method == 'POST':
        tempo = request.form.get('tempo', '')
        volume = request.form.get('volume', '')
        frequencia = request.form.get('frequencia', '')
        cargaMes = request.form.get('cargaMes', '')
        cargaAno = request.form.get('cargaAno', '')
        
        atividade_indice = session.get('atividade_selecionada', 0)
        atividades_processadas = session.get('atividades_processadas', [])
        while len(atividades_processadas) <= atividade_indice:
            atividades_processadas.append({})
        atividades_processadas[atividade_indice] = {
            'tempo': tempo,
            'volume': volume,
            'frequencia': frequencia,
            'cargaMes': cargaMes,
            'cargaAno': cargaAno
        }
        session['atividades_processadas'] = atividades_processadas
        session['demanda_data'] = atividades_processadas[atividade_indice]
        return redirect('/execucao')
    
    atividade_data = session.get('atividade_data', {})
    atividades_disponiveis = session.get('atividades_disponiveis', [])
    atividade_indice = session.get('atividade_selecionada')
    atividade_numero = None
    if isinstance(atividade_indice, int) and 0 <= atividade_indice < len(atividades_disponiveis):
        atividade_numero = atividade_indice + 1

    return render_template(
        'demanda.html',
        produto=atividade_data.get('produto', ''),
        atividade_selecionada=atividade_data.get('atividades', ''),
        atividade_numero=atividade_numero,
        total_atividades=len(atividades_disponiveis)
    )


@app.route('/execucao', methods=['GET', 'POST'])
@require_login
def execucao():
    if request.method == 'POST':
        executor = request.form.get('executor', '')
        atividade_data = session.get('atividade_data', {})
        demanda_data = session.get('demanda_data', {})
        
        atividade_indice = session.get('atividade_selecionada', 0)
        atividades_disponiveis = session.get('atividades_disponiveis', [])
        atividades_processadas = session.get('atividades_processadas', [])
        while len(atividades_processadas) <= atividade_indice:
            atividades_processadas.append({})
        atividades_processadas[atividade_indice]['executor'] = executor
        session['atividades_processadas'] = atividades_processadas

        if atividade_indice + 1 < len(atividades_disponiveis):
            session['atividade_selecionada'] = atividade_indice + 1
            return redirect('/demanda')

        resultado_data = {
            **atividade_data,
            **atividades_processadas[atividade_indice],
            'executor': executor
        }
        
        try:
            conn = get_db_connection()
            cursor = conn.cursor()

            atividades_para_salvar = session.get('atividades_disponiveis', [])
            if not atividades_para_salvar:
                atividades_para_salvar = [resultado_data.get('atividades', '')]

            registros_salvos = []
            for indice, atividade in enumerate(atividades_para_salvar):
                dados_atividade = atividades_processadas[indice] if indice < len(atividades_processadas) else {}
                cursor.execute('''
                    INSERT INTO atividades (setor_nome, produto, atividades, comentarios,
                        executor, tempo, volume, frequencia, cargaMes, cargaAno, usuario_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ''', (resultado_data.get('setor_nome', ''), resultado_data.get('produto', ''),
                       atividade, resultado_data.get('comentarios', ''), dados_atividade.get('executor', ''),
                       dados_atividade.get('tempo', ''), dados_atividade.get('volume', ''),
                       dados_atividade.get('frequencia', ''), dados_atividade.get('cargaMes', ''),
                       dados_atividade.get('cargaAno', ''), session.get('usuario')))
                registros_salvos.append({**atividade_data, **dados_atividade, 'atividades': atividade})
            
            cursor.execute('''
                INSERT INTO resultados (setor_nome, executor, produto, atividades, comentarios, 
                    tempo, volume, frequencia, cargaMes, cargaAno, usuario_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', (resultado_data.get('setor_nome', ''), executor, resultado_data.get('produto', ''), 
                   resultado_data.get('atividades', ''), resultado_data.get('comentarios', ''),
                   resultado_data.get('tempo', ''), resultado_data.get('volume', ''),
                   resultado_data.get('frequencia', ''), resultado_data.get('cargaMes', ''),
                   resultado_data.get('cargaAno', ''), session.get('usuario')))
            resultado_id = cursor.lastrowid
            
            conn.commit()
            conn.close()
            
            session['resultado_id'] = resultado_id
        except Exception as e:
            print(f'Erro ao salvar resultado: {str(e)}')
        
        session['resultado_data'] = resultado_data
        session['resultado_data']['atividades_processadas'] = atividades_processadas
        return redirect('/resultado')
    
    atividade_indice = session.get('atividade_selecionada', 0)
    atividades_disponiveis = session.get('atividades_disponiveis', [])
    atividade_data = session.get('atividade_data', {})
    return render_template(
        'execucao.html',
        atividade_selecionada=atividades_disponiveis[atividade_indice] if atividade_indice < len(atividades_disponiveis) else atividade_data.get('atividades', ''),
        atividade_numero=atividade_indice + 1,
        total_atividades=len(atividades_disponiveis)
    )


@app.route('/resultado')
@require_login
def resultado():
    data = session.get('resultado_data', {})
    return render_template('resultado.html', data=data)


@app.route('/editar-resultado')
@require_login
def editar_resultado():
    data = session.get('resultado_data', {})
    return render_template('editar_resultado.html', data=data)


@app.route('/salvar-edicao-resultado', methods=['POST'])
@require_login
def salvar_edicao_resultado():
    setor_nome = request.form.get('setor_nome', '')
    executor = request.form.get('executor', '')
    produto = request.form.get('produto', '')
    atividades = request.form.get('atividades', '')
    comentarios = request.form.get('comentarios', '')
    tempo = request.form.get('tempo', '')
    volume = request.form.get('volume', '')
    frequencia = request.form.get('frequencia', '')
    carga_mes = request.form.get('carga_mes', '')
    carga_ano = request.form.get('carga_ano', '')
    
    resultado_data = {
        'setor_nome': setor_nome,
        'executor': executor,
        'produto': produto,
        'atividades': atividades,
        'comentarios': comentarios,
        'tempo': tempo,
        'volume': volume,
        'frequencia': frequencia,
        'cargaMes': carga_mes,
        'cargaAno': carga_ano,
        'carga_mes': carga_mes,
        'carga_ano': carga_ano
    }
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        resultado_id = session.get('resultado_id')
        
        if resultado_id:
            cursor.execute('''
                UPDATE resultados 
                SET setor_nome=%s, executor=%s, produto=%s, atividades=%s, comentarios=%s, 
                    tempo=%s, volume=%s, frequencia=%s, cargaMes=%s, cargaAno=%s
                WHERE id=%s AND usuario_id=%s
            ''', (setor_nome, executor, produto, atividades, comentarios, tempo, volume, 
                   frequencia, carga_mes, carga_ano, resultado_id, session.get('usuario')))
        else:
            cursor.execute('''
                INSERT INTO resultados (setor_nome, executor, produto, atividades, comentarios, 
                    tempo, volume, frequencia, cargaMes, cargaAno, usuario_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', (setor_nome, executor, produto, atividades, comentarios, tempo, volume, 
                   frequencia, carga_mes, carga_ano, session.get('usuario')))
            resultado_id = cursor.lastrowid
        
        conn.commit()
        conn.close()
        
        session['resultado_data'] = resultado_data
        session['resultado_id'] = resultado_id
        session.modified = True
        
        flash('✓ Resultado salvo com sucesso!', 'success')
    except Exception as e:
        print(f'Erro ao salvar resultado: {str(e)}')
        flash('Erro ao salvar resultado. Tente novamente.', 'error')
    
    return redirect('/resultado')


@app.route('/chat', methods=['POST'])
def chat():
    data = request.json
    mensagem = data.get('mensagem', '')
    if not mensagem:
        return jsonify({'resposta': 'Mensagem vazia.'})
    if client is None:
        return jsonify({'resposta': 'OpenAI API key não configurada.'})
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": mensagem}]
        )
        resposta = response.choices[0].message.content
        return jsonify({'resposta': resposta})
    except Exception as e:
        return jsonify({'resposta': f'Erro: {str(e)}'})


@app.route('/relatorio')
@require_login
def relatorio():
    if not usuario_eh_admin():
        return redirect('/menu')
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT id, setor_nome, executor, produto, atividades, comentarios, 
               tempo, volume, frequencia, cargaMes, cargaAno, usuario_id, timestamp
        FROM atividades 
        ORDER BY id DESC
    """)
    resultados = cursor.fetchall()
    conn.close()
    
    dados = []
    for resultado in resultados:
        tamanho = len(resultado)
        dados.append({
            'id': resultado[0] if tamanho > 0 else None,
            'setor_nome': resultado[1] if tamanho > 1 else '',
            'executor': resultado[2] if tamanho > 2 and resultado[2] is not None else '',
            'produto': resultado[3] if tamanho > 3 else '',
            'atividades': resultado[4] if tamanho > 4 else '',
            'comentarios': resultado[5] if tamanho > 5 and resultado[5] is not None else '',
            'tempo': resultado[6] if tamanho > 6 and resultado[6] is not None else '',
            'volume': resultado[7] if tamanho > 7 and resultado[7] is not None else '',
            'frequencia': resultado[8] if tamanho > 8 and resultado[8] is not None else '',
            'cargaMes': resultado[9] if tamanho > 9 and resultado[9] is not None else '',
            'cargaAno': resultado[10] if tamanho > 10 and resultado[10] is not None else '',
            'usuario_id': resultado[11] if tamanho > 11 and resultado[11] is not None else '',
            'timestamp': resultado[12] if tamanho > 12 else ''
        })
    
    return render_template('relatorio.html', resultados=dados)


@app.route('/exportar-excel')
@require_login
def exportar_excel():
    if not usuario_eh_admin():
        return redirect('/menu')
    
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT id, setor_nome, executor, produto, atividades, comentarios, 
               tempo, volume, frequencia, cargaMes, cargaAno, usuario_id, timestamp
        FROM resultados
        ORDER BY timestamp DESC
    ''')
    resultados = cursor.fetchall()
    conn.close()
    
    wb = Workbook()
    ws = wb.active
    ws.title = "Resultados"
    
    ws.column_dimensions['A'].width = 12
    ws.column_dimensions['B'].width = 30
    ws.column_dimensions['C'].width = 18
    ws.column_dimensions['D'].width = 25
    ws.column_dimensions['E'].width = 35
    ws.column_dimensions['F'].width = 30
    ws.column_dimensions['G'].width = 12
    ws.column_dimensions['H'].width = 12
    ws.column_dimensions['I'].width = 15
    ws.column_dimensions['J'].width = 15
    ws.column_dimensions['K'].width = 15
    ws.column_dimensions['L'].width = 15
    ws.column_dimensions['M'].width = 20
    
    header_fill = PatternFill(start_color="2d60d5", end_color="2d60d5", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    headers = ['ID', 'Setor', 'Executor', 'Produto', 'Atividades', 'Comentários', 
               'Tempo', 'Volume', 'Frequência', 'Carga/Mês', 'Carga/Ano', 'Usuário', 'Data/Hora']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col)
        cell.value = header
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        cell.border = border
    
    data_alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    
    for row, resultado in enumerate(resultados, 2):
        ws.cell(row=row, column=1).value = resultado[0]
        ws.cell(row=row, column=2).value = resultado[1]
        ws.cell(row=row, column=3).value = resultado[2]
        ws.cell(row=row, column=4).value = resultado[3]
        ws.cell(row=row, column=5).value = resultado[4]
        ws.cell(row=row, column=6).value = resultado[5]
        ws.cell(row=row, column=7).value = resultado[6]
        ws.cell(row=row, column=8).value = resultado[7]
        ws.cell(row=row, column=9).value = resultado[8]
        ws.cell(row=row, column=10).value = resultado[9]
        ws.cell(row=row, column=11).value = resultado[10]
        ws.cell(row=row, column=12).value = resultado[11]
        ws.cell(row=row, column=13).value = resultado[12]
        
        for col in range(1, 14):
            cell = ws.cell(row=row, column=col)
            cell.alignment = data_alignment
            cell.border = border
    
    ws.freeze_panes = "A2"
    
    temp_dir = os.path.join(os.path.dirname(__file__), 'temp_downloads')
    os.makedirs(temp_dir, exist_ok=True)
    
    filename = f"Relatorio_Resultados_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    filepath = os.path.join(temp_dir, filename)
    
    wb.save(filepath)
    
    return send_file(
        filepath,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get('PORT', 5000)),
        debug=os.environ.get('FLASK_DEBUG', '0') == '1'
    )