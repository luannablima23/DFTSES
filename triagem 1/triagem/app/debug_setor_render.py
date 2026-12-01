import json
import re
import app_fixed

app = app_fixed.app
app.testing = True
with app.test_client() as c:
    with c.session_transaction() as sess:
        sess['usuario'] = 'admin'
    r = c.get('/setor')
    print('status', r.status_code)
    text = r.get_data(as_text=True)
    idx = text.find('const unidades = ')
    print('const unidades idx', idx)
    if idx != -1:
        snippet = text[idx:idx+300]
        print(snippet)
    idx2 = text.find('const inferioresFallback')
    print('const inferioresFallback idx', idx2)
    if idx2 != -1:
        print(text[idx2:idx2+120])
    m = re.search(r'const unidades = (\{.*?\});', text, flags=re.S)
    print('regex match unidades', bool(m))
    if m:
        try:
            unidades = json.loads(m.group(1))
            print('keys count', len(unidades))
            key = 'SUPERINTENDÊNCIA DE PLANEJAMENTO E FINANÇAS'
            print('has key', key in unidades)
            if key in unidades:
                print('inferiores len', len(unidades[key].get('inferiores', [])))
                print('first 5', unidades[key]['inferiores'][:5])
        except Exception as e:
            print('json load error', e)
    else:
        print('unidades not found')
