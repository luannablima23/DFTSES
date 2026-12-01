import psycopg2

try:
    conn = psycopg2.connect(
        host="10.14.8.144",
        database="triagemdb",
        user="triagemapp",
        password="P8Y%Q@pa7sC5",
        port="5432"
    )

    print("Conectado com sucesso!")

    conn.close()

except Exception as e:
    print("Erro:", e)
