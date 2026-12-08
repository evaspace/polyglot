"""Write glossary.txt (never-translate terms) from morgan's data.py: project names, tags, skill names.
Usage: .venv/bin/python tools/seed_glossary.py /opt/pierref/morgan/data.py >> glossary.txt"""
import ast
import sys

tree = ast.parse(open(sys.argv[1], encoding="utf-8").read())
data = {n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
terms = set()
for p in ast.literal_eval(data["PROJECTS"]):
    terms.add(p["name"])
    terms.update(p.get("tags") or [])
for cat in ast.literal_eval(data["SKILLS"]):
    terms.update(i["name"] for i in cat.get("icons", []))
for t in sorted(terms, key=str.lower):
    for v in dict.fromkeys((t, t.lower(), t.upper())):
        print(v)
