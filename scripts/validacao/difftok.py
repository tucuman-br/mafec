import re, sys, difflib, os
p = os.path.join(os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))), "compara/valida", f"pair_{sys.argv[1]}")
def toks(f):
    s = re.sub(r"//[^\n]*", "", open(f"{p}/{f}").read())
    return re.findall(r"\w+|[^\w\s]", s)
a, b = toks("A.c"), toks("B.c")
print("símbolos A:", len(a), " B:", len(b))
n = 0
for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
    if tag == "equal":
        continue
    n += 1
    if n > 12:
        break
    print(f"--- {tag}")
    print("  contexto :", " ".join(a[max(0, i1 - 10):i1]))
    print("  em A     :", " ".join(a[i1:i2])[:220])
    print("  em B     :", " ".join(b[j1:j2])[:220])
