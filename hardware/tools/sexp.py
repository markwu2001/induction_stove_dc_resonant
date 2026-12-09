import re
TOK = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
class Sym(str): pass
def parse(text):
    stack=[[]]; pos=0
    while True:
        m=TOK.match(text,pos)
        if not m or m.end()==pos: break
        pos=m.end()
        if m.group(1): stack.append([])
        elif m.group(2):
            l=stack.pop(); stack[-1].append(l)
        elif m.group(3) is not None: stack[-1].append(m.group(3).replace('\\"','"'))
        else: stack[-1].append(Sym(m.group(4)))
    return stack[0][0]
def dump(x, ind=0):
    if isinstance(x,list):
        if not x: return "()"
        simple = all(not isinstance(e,list) for e in x)
        if simple: return "(" + " ".join(dump(e) for e in x) + ")"
        out="(" + dump(x[0])
        for e in x[1:]:
            out += "\n" + "\t"*(ind+1) + dump(e, ind+1)
        return out + "\n" + "\t"*ind + ")"
    if isinstance(x,Sym): return str(x)
    return '"' + x.replace('"','\\"') + '"'
def find(lst, head):
    return [e for e in lst if isinstance(e,list) and e and e[0]==head]
