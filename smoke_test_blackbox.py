# smoke_test_blackbox.py — teste de CAIXA PRETA
# Roda FORA do Django, contra o servidor em execução (via HTTP).
import sys
import requests

BASE = "http://127.0.0.1:8000"
USER = "Merendeira"                # ← TROQUE pelo seu usuário
PASSWORD = "adolf1234"         # ← TROQUE pela sua senha

ROTAS = [
    ("GET", "/",                          200),
    ("GET", "/login/",                    200),
    ("GET", "/cadastro/",                 200),
    ("GET", "/password_reset/",           200),
    ("GET", "/dashboard/",                200),
    ("GET", "/alimentos/",                200),
    ("GET", "/alimentos/criar/",          200),
    ("GET", "/movimentacao/",             200),
    ("GET", "/relatorios/",               200),
    ("GET", "/relatorios/entradas/",      200),
    ("GET", "/relatorios/saidas/",        200),
    ("GET", "/relatorios/entradas/pdf/",  200),
    ("GET", "/auditoria/",                302),
    ("GET", "/contas/aprovar/",           302),
]


def login(session):
    session.get(f"{BASE}/login/")
    csrf = session.cookies.get("csrftoken")
    r = session.post(
        f"{BASE}/login/",
        data={"username": USER, "password": PASSWORD, "csrfmiddlewaretoken": csrf},
        headers={"Referer": f"{BASE}/login/"},
        allow_redirects=False,
    )
    return r.status_code in (301, 302)


def main():
    s = requests.Session()
    if not login(s):
        print(f"❌ Login falhou para '{USER}'. Verifique credenciais.")
        sys.exit(1)
    print(f"✓ Login OK como '{USER}'\n")

    falhas = 0
    print(f"{'MÉTODO':6} {'ROTA':32} {'ESP':4} {'OBT':6} RESULTADO")
    print("-" * 70)
    for method, rota, esp in ROTAS:
        try:
            r = s.request(method, f"{BASE}{rota}", allow_redirects=False)
            ok, codigo = (r.status_code == esp), r.status_code
        except requests.RequestException as e:
            ok, codigo = False, e.__class__.__name__
        if not ok:
            falhas += 1
        print(f"{method:6} {rota:32} {esp:<4} {codigo!s:<6} {'✓' if ok else '✗'}")

    print(f"\nTotal: {len(ROTAS)} rotas | {falhas} falha(s)")
    sys.exit(0 if falhas == 0 else 1)


if __name__ == "__main__":
    main()