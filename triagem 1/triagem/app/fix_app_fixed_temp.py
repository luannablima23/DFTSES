from pathlib import Path

path = Path('app_fixed.py')
text = path.read_text(encoding='utf-8')
start = text.find("    superiores = list(DEFAULT_UNIDADES_DATA.keys())")
end = text.find("@app.route('/dashboard'", start)
if start == -1 or end == -1:
    raise SystemExit('Markers not found')
replacement = (
    "    superiores = list(DEFAULT_UNIDADES_DATA.keys())\n"
    "    unidades_json = json.dumps(DEFAULT_UNIDADES_DATA)\n"
    "    return render_template('setor.html', superiores=superiores, unidades_json=unidades_json)\n\n"
)
path.write_text(text[:start] + replacement + text[end:], encoding='utf-8')
print('patched')
