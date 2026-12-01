from app import app

with app.test_client() as client:
    response = client.post('/login', data={'usuario':'admin', 'senha':'admin123'}, follow_redirects=False)
    print('status', response.status_code)
    print('location', response.headers.get('Location'))
    print('body snippet:')
    print(response.get_data(as_text=True)[:400])
