from ldap3 import Server
from ldap3 import Connection

usuario = input("Usuario AD: ")
senha = input("Senha: ")

server = Server(
    "adpx01.saude.mg.gov.br",
    port=636,
    use_ssl=True
)

try:

    conn = Connection(
        server,
        user=f"{usuario}@saude.mg.gov.br",
        password=senha,
        auto_bind=True
    )

    print("Login OK")

except Exception as e:

    print("Erro:", e)
