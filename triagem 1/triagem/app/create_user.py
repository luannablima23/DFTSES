import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(BASE_DIR, 'database.db')

conn = sqlite3.connect(DATABASE_PATH)
cursor = conn.cursor()
cursor.execute('''CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT UNIQUE,
    senha TEXT,
    perfil TEXT DEFAULT 'consulta'
)''')

cursor.execute("SELECT 1 FROM usuarios WHERE usuario = 'admin'")
if cursor.fetchone() is None:
    cursor.execute("INSERT INTO usuarios (usuario, senha, perfil) VALUES ('admin', 'admin123', 'admin')")
else:
    cursor.execute("UPDATE usuarios SET senha = 'admin123', perfil = 'admin' WHERE usuario = 'admin'")

conn.commit()
conn.close()

print("Usuário 'admin' criado/atualizado com sucesso!")
print("Credenciais:")
print("  Usuário: admin")
print("  Senha: admin123")