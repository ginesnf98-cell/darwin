from agents.dna import crear_generacion_inicial
from agents.portfolio import Portfolio
from evolve import sabiduria


def _item(agente, score, notas, eliminado=False):
    p = Portfolio()
    p.memoria.agregar([{"tipo": "patron", "tema": "SPY", "nota": n, "relevancia": r}
                       for n, r in notas], "2015-09-29")
    return {"agente": agente, "portfolio": p,
            "resultado": {"score": score, "eliminado": eliminado}}


def test_guarda_lecciones_de_los_mejores_sin_duplicar(tmp_path):
    path = tmp_path / "wisdom.json"
    a, b, c = crear_generacion_inicial()[:3]
    clasif = [
        _item(a, 0.72, [("Comprar en pánico con VIX>23", 3), ("nota menor", 1)]),
        _item(b, 0.30, [("Esto no debería entrar", 3)], eliminado=True),
        _item(c, 0.55, [("TLT cubre en caídas", 2)]),
    ]
    libro = sabiduria.actualizar(clasif, 4, "2016-04-01", path=path)
    notas = [l["nota"] for l in libro]
    assert "Comprar en pánico con VIX>23" in notas
    assert "Esto no debería entrar" not in notas
    # repetir el checkpoint no duplica
    libro2 = sabiduria.actualizar(clasif, 5, "2016-07-01", path=path)
    assert len(libro2) == len(libro)


def test_resumen_prioriza_la_liga(tmp_path):
    path = tmp_path / "wisdom.json"
    agentes = crear_generacion_inicial()
    cons = next(x for x in agentes if x.perfil_riesgo == "conservador")
    agr = next(x for x in agentes if x.perfil_riesgo == "agresivo")
    sabiduria.actualizar([_item(cons, 0.6, [("lección conservadora", 1)]),
                          _item(agr, 0.7, [("lección agresiva", 3)])], 1, "x", path=path)
    texto = sabiduria.resumen("conservador", max_n=1, path=path)
    assert "lección conservadora" in texto


def test_resumen_vacio(tmp_path):
    assert "todavía no hay" in sabiduria.resumen(path=tmp_path / "no.json")
