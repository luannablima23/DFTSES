from flask import Flask, render_template, request, redirect, session, jsonify
from openai import OpenAI
import sqlite3
import json
import os
from datetime import datetime

try:
    from openpyxl import load_workbook
except ImportError:
    load_workbook = None

app = Flask(__name__)
app.secret_key = 'segredo123'
client = OpenAI(api_key="SUA_API_KEY_AQUI")  # Replace with your OpenAI key

# Complete DEFAULT_UNIDADES_DATA - basic structure, extend as needed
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
            'SUPERINTENDÊNCIA DE INTEGRAÇÃO REGIONAL',
            '-'
        ],
        
    },
    'ASSESSORIA DE COMUNICACAO SOCIAL': {'inferiores': []},
    'ASSESSORIA DE PARCERIAS': {'inferiores': []},
    'ASSESSORIA DE TECNOLOGIA E INFORMACAO': {'inferiores': []},
    'ASSESSORIA ESTRATEGICA': {'inferiores': []},
    'ASSESSORIA JURIDICA': {'inferiores': []},
    'AUDITORIA DO SUS-MG': {'inferiores': []},
    'CONTROLADORIA SETORIAL': {'inferiores': []},
    'GABINETE': {'inferiores': []},
    'SUBSECRETARIA DE ACESSO A SERVICOS DE SAUDE': {'inferiores': []},
    'SUBSECRETARIA DE GESTAO E FINANÇAS': {'inferiores': []},
    'SUBSECRETARIA DE REDES DE ATENCAO A SAUDE': {'inferiores': []},
    'SUBSECRETARIA DE REGIONALIZACAO': {'inferiores': []},
    'SUBSECRETARIA DE VIGILANCIA EM SAUDE': {'inferiores': []},
    'SUPERINTENDENCIA DE ASSISTENCIA FARMACEUTICA': {'inferiores': []},
    'SUPERINTENDENCIA DE ATENCAO ESPECIALIZADA': {'inferiores': []},
    'SUPERINTENDENCIA DE ATENCAO PRIMARIA': {'inferiores': []},
    'SUPERINTENDENCIA DE CONTRATACAO E PROCESSAMENTO DE SERVICOS DE SAUDE': {'inferiores': []},
    'SUPERINTENDENCIA DE GESTAO E DESENVOLVIMENTO DE PESSOAS': {'inferiores': []},
    'SUPERINTENDENCIA DE INFRAESTRUTURA, LOGISTICA E CONTRATACOES': {'inferiores': []},
    'SUPERINTENDENCIA DE INTEGRACAO REGIONAL': {'inferiores': []},
    'SUPERINTENDENCIA DE JUDICIALIZACAO DA SAUDE': {'inferiores': []},
    'SUPERINTENDENCIA DE PLANEJAMENTO E FINANCAS': {'inferiores': []},
    'SUPERINTENDENCIA DE POLITICAS DE ATENCAO HOSPITALAR': {'inferiores': []},
    'SUPERINTENDENCIA DE REGULACAO DO ACESSO': {'inferiores': []},
    'SUPERINTENDENCIA DE VIGILANCIA EPIDEMIOLOGICA': {'inferiores': []},
    'SUPERINTENDENCIA DE VIGILANCIA SANITARIA': {'inferiores': []},
}

DEFAULT_INFERIORES_LIST = DEFAULT_UNIDADES_DATA['SUPERINTENDÊNCIA DE PLANEJAMENTO E FINANÇAS']['inferiores']

for key, value in DEFAULT_UNIDADES_DATA.items():
    if not value.get('inferiores'):
        value['inferiores'] = DEFAULT_INFERIORES_LIST.copy()


def init_db():
    conn = sqlite3.connect('database.db')
    cursor = conn.cursor()
    
    # Verifica se setores existe e tem a coluna timestamp
    try:
        cursor.execute("PRAGMA table_info(setores)")
        setores_columns = [column[1] for column in cursor.fetchall()]
        if 'timestamp' not in setores_columns:
            cursor.execute("DROP TABLE IF EXISTS setores")
    except:
        pass
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY,
        usuario TEXT UNIQUE,
        senha TEXT
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS setores (
        id INTEGER PRIMARY KEY,
        nome TEXT,
        informacao TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS atividades (
        id INTEGER PRIMARY KEY,
        setor_nome TEXT,
        produto TEXT,
        atividades TEXT,
        comentarios TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )''')
    # Add default admin if not exists
    try:
        cursor.execute("INSERT INTO usuarios (usuario, senha) VALUES ('admin', '123')")
    except sqlite3.IntegrityError:
        pass
    conn.commit()
    conn.close()

init_db()

def require_login(f):
    def decorated(*args, **kwargs):
        if 'usuario' not in session:
            return redirect('/login')
        return f(*args, **kwargs)
    decorated.__name__ = f.__name__
    return decorated

@app.route('/')
def index():
    if 'usuario' in session:
        return redirect('/menu')
    return redirect('/login')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        usuario = request.form['usuario']
        senha = request.form['senha']
        conn = sqlite3.connect('database.db')
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM usuarios WHERE usuario=? AND senha=?", (usuario, senha))
        user = cursor.fetchone()
        conn.close()
        if user:
            session['usuario'] = usuario
            return redirect('/menu')
        else:
            return render_template('login.html', error='Credenciais inválidas')
    return render_template('login.html')

@app.route('/menu')
@require_login
def menu():
    return render_template('menu.html')

@app.route('/setor', methods=['GET', 'POST'])
@require_login
def setor():
    if request.method == 'POST':
        superior = request.form['superior']
        inferior = request.form['inferior']
        setor_nome = f"{superior} > {inferior}"
        session['setor_selecionado'] = {'superior': superior, 'inferior': inferior, 'nome': setor_nome}
        return redirect('/atividades')
    
    superiores = list(DEFAULT_UNIDADES_DATA.keys())
    unidades_json = json.dumps(DEFAULT_UNIDADES_DATA)
    inferiores_fallback = json.dumps([])

    return render_template('setor.html', superiores=superiores, unidades_json=unidades_json, inferiores_fallback=inferiores_fallback)

@app.route('/dashboard', methods=['GET', 'POST'])
@require_login
def dashboard():
    if request.method == 'POST':
        setor = request.form['setor']
        info = request.form['info']
        conn = sqlite3.connect('database.db')
        cursor = conn.cursor()
        cursor.execute("INSERT INTO setores (nome, informacao) VALUES (?, ?)", (setor, info))
        conn.commit()
        conn.close()
        return redirect('/menu')  # or /atividades

    conn = sqlite3.connect('database.db')
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM setores ORDER BY timestamp DESC")
    dados = cursor.fetchall()
    selecionado = session.get('setor_selecionado', {})
    conn.close()

    return render_template('dashboard.html', dados=dados, selecionado=selecionado)

@app.route('/consultar')
@require_login
def consultar():
    conn = sqlite3.connect('database.db')
    cursor = conn.cursor()
    cursor.execute("SELECT id, setor_nome, produto, atividades, comentarios, timestamp FROM atividades ORDER BY timestamp DESC")
    atividades = cursor.fetchall()
    conn.close()
    return render_template('consultar.html', atividades=atividades)

@app.route('/atividades', methods=['GET', 'POST'])
@require_login
def atividades():
    if request.method == 'POST':
        produto = request.form['produto']
        atividades_txt = request.form['atividades']
        comentarios = request.form.get('comentarios', '')
        setor = session.get('setor_selecionado', {})
        setor_nome = setor.get('nome', 'Não definido')
        
        # Salva em sessão para demanda
        session['atividade_temp'] = {
            'setor_nome': setor_nome,
            'superior': setor.get('superior', ''),
            'inferior': setor.get('inferior', ''),
            'produto': produto,
            'atividades': atividades_txt,
            'comentarios': comentarios
        }
        return redirect('/demanda')

    return render_template('atividades.html')


@app.route('/demanda', methods=['GET', 'POST'])
@require_login
def demanda():
    if request.method == 'POST':
        tempo = request.form.get('tempo', '')
        volume = request.form.get('volume', '')
        frequencia = request.form.get('frequencia', '')
        carga_mes = request.form.get('cargaMes', '')
        carga_ano = request.form.get('cargaAno', '')
        
        # Salva em sessão para execução
        atividade = session.get('atividade_temp', {})
        atividade.update({
            'tempo': tempo,
            'volume': volume,
            'frequencia': frequencia,
            'carga_mes': carga_mes,
            'carga_ano': carga_ano
        })
        session['atividade_temp'] = atividade
        return redirect('/execucao')
    
    return render_template('demanda.html')


@app.route('/execucao', methods=['GET', 'POST'])
@require_login
def execucao():
    if request.method == 'POST':
        executor = request.form.get('executor', '')

        # Monta/atualiza dados temporários
        data = session.get('atividade_temp', {})
        data['executor'] = executor
        session['atividade_temp'] = data

        # Persiste no banco (mesma lógica de /confirmar-atividades)
        setor = session.get('setor_selecionado', {})
        data.setdefault('superior', setor.get('superior', ''))
        data.setdefault('inferior', setor.get('inferior', ''))

        conn = sqlite3.connect('database.db')
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO atividades (setor_nome, produto, atividades, comentarios) VALUES (?, ?, ?, ?)",
            (data.get('setor_nome', ''), data.get('produto', ''), data.get('atividades', ''), data.get('comentarios', ''))
        )
        conn.commit()
        conn.close()

        # Limpa temporário e leva direto ao resultado
        session.pop('atividade_temp', None)
        session['atividade_data'] = data
        session['resultado_salvo'] = True
        return redirect('/resultado')
    
    return render_template('execucao.html')



    return render_template('execucao.html')



@app.route('/revisar-atividades')
@require_login
def revisar_atividades():
    data = session.get('atividade_temp', {})
    if not data:
        return redirect('/atividades')
    return render_template('revisar_atividades.html', data=data)


@app.route('/confirmar-atividades', methods=['POST'])
@require_login
def confirmar_atividades():
    data = session.get('atividade_temp', {})
    if not data:
        return redirect('/atividades')
    
    # Garante que a seleção de setor esteja no resultado
    setor = session.get('setor_selecionado', {})
    data.setdefault('superior', setor.get('superior', ''))
    data.setdefault('inferior', setor.get('inferior', ''))
    
    # Salva no banco de dados
    conn = sqlite3.connect('database.db')
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO atividades (setor_nome, produto, atividades, comentarios) VALUES (?, ?, ?, ?)",
        (data['setor_nome'], data['produto'], data['atividades'], data['comentarios'])
    )
    conn.commit()
    conn.close()
    
    # Limpa a sessão temporária
    session.pop('atividade_temp', None)
    session['atividade_data'] = data
    return redirect('/resultado')

@app.route('/resultado')
@require_login
def resultado():
    data = session.get('atividade_data', {}) if 'atividade_data' in session else {}
    if not data:
        return redirect('/menu')
    return render_template('resultado.html', data=data)


@app.route('/editar-resultado', methods=['GET'])
@require_login
def editar_resultado():
    data = session.get('atividade_data', {}) if 'atividade_data' in session else {}
    if not data:
        return redirect('/menu')
    return render_template('editar_resultado.html', data=data)


@app.route('/salvar-edicao-resultado', methods=['POST'])
@require_login
def salvar_edicao_resultado():
    data = session.get('atividade_data', {})
    if not data:
        return redirect('/menu')

    # Atualiza dados em sessão
    old_produto = data.get('produto', '')

    data.update({
        'executor': request.form.get('executor', ''),
        'produto': request.form.get('produto', ''),
        'atividades': request.form.get('atividades', ''),
        'comentarios': request.form.get('comentarios', ''),
        'tempo': request.form.get('tempo', ''),
        'volume': request.form.get('volume', ''),
        'frequencia': request.form.get('frequencia', ''),
        'carga_mes': data.get('carga_mes', ''),
        'carga_ano': data.get('carga_ano', ''),
    })

    # Atualiza no banco
    conn = sqlite3.connect('database.db')
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE atividades SET produto=?, atividades=?, comentarios=? WHERE setor_nome=? AND produto=?",
        (data.get('produto', ''), data.get('atividades', ''), data.get('comentarios', ''), data.get('setor_nome', ''), old_produto)
    )
    conn.commit()
    conn.close()

    session['atividade_data'] = data
    return redirect('/resultado')


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')

@app.route('/chat', methods=['POST'])
def chat():
    data = request.json
    mensagem = data.get('mensagem', '')
    if not mensagem:
        return jsonify({'resposta': 'Mensagem vazia.'})
    
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": mensagem}]
        )
        resposta = response.choices[0].message.content
        return jsonify({'resposta': resposta})
    except Exception as e:
        return jsonify({'resposta': f'Erro: {str(e)}'})

if __name__ == "__main__":
    app.run(debug=True, port=5000)
