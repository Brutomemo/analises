"""
apontamentos.py — Fluxo de revisão/apontamentos de APAs, snapshot antes/depois e estatísticas.

Suporta:
- Status da APA: 'finalizada' vs 'pendente' (pendente de apontamentos)
- 7 fases de apontamento (Delta, Oficiais, Equipe Principal, Equipe Subsequente,
  Equipe Predecessora, Equipe Principal, Delta Finalização)
- Snapshot inicial (antes) e cálculo estruturado de diferenças (antes vs depois)
- Estatísticas de correções ortográficas, técnicas trocadas, técnicas não apontadas,
  ranking por negociador e testes de tendência/aleatoriedade.
"""

from __future__ import annotations

import difflib
import json
import unicodedata
from datetime import datetime
from typing import Any

import pandas as pd
from scipy import stats

STATUS_FINALIZADA = "finalizada"
STATUS_PENDENTE = "pendente"

STATUS_LABELS: dict[str, str] = {
    STATUS_FINALIZADA: "APA Finalizada",
    STATUS_PENDENTE: "APA Pendente de Apontamentos",
}

TIPOS_APONTAMENTO: list[str] = [
    "Correção ortográfica",
    "Ausência de técnicas",
    "Discordância de técnica aplicada",
    "Implementação (conteúdo faltante)",
    "Questionamento",
    "Alteração geral",
]

_MAPA_TIPO_LEGADO: dict[str, str] = {
    "Alteração": "Alteração geral",
    "Correção": "Correção ortográfica",
    "Implementação": "Implementação (conteúdo faltante)",
    "Questionamento": "Questionamento",
}

FASES_APONTAMENTO: list[dict[str, Any]] = [
    {"id": "fase_1_delta", "ordem": 1, "titulo": "1 - Delta"},
    {"id": "fase_2_oficiais", "ordem": 2, "titulo": "2 - Oficiais"},
    {"id": "fase_3_equipe_principal", "ordem": 3, "titulo": "3 - Equipe Principal"},
    {"id": "fase_4_equipe_subsequente", "ordem": 4, "titulo": "4 - Equipe Subsequente"},
    {"id": "fase_5_equipe_predecessora", "ordem": 5, "titulo": "5 - Equipe Predecessora"},
    {"id": "fase_6_equipe_principal_2", "ordem": 6, "titulo": "6 - Equipe Principal"},
    {"id": "fase_7_delta_finalizacao", "ordem": 7, "titulo": "7 - Delta Finalização"},
]

CAMPOS_MONITORADOS_SNAPSHOT: list[str] = [
    "Data da ocorrência",
    "Modalidade do incidente",
    "Tipologia",
    "Motivação",
    "Forma de Transição",
    "Resolução",
    "Negociador Principal",
    "Negociador Secundário",
    "Negociador Anotador",
    "Negociador Líder",
    "Negociador Auxiliar de Informações",
    "Negociador Auxiliar de Logística",
    "Profissional de Saúde Mental",
    "TRANSCRIÇÃO DO CAUSADOR",
    "TRANSCRIÇÃO DO NEGOCIADOR PRINCIPAL",
    "TRANSCRIÇÃO DO NEGOCIADOR SECUNDÁRIO",
    "Tempo de Negociação Real",
    "Tempo de Negociação Tática",
    "Uniforme Usado",
    "Sexo do Causador",
]


def _texto_limpo(val: Any) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    return str(val).strip()


def _normalizar_sem_acento(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(sem_acento.lower().split())


def _similaridade(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def normalizar_status_apa(valor: Any) -> str:
    s = _texto_limpo(valor).lower()
    if s in (STATUS_PENDENTE, "pendente de apontamentos", "em desenvolvimento", "rascunho"):
        return STATUS_PENDENTE
    return STATUS_FINALIZADA


def estrutura_apontamentos_padrao() -> dict[str, Any]:
    """Retorna estrutura vazia padrão para apontamentos_dados."""
    fases = {}
    for f in FASES_APONTAMENTO:
        fases[f["id"]] = {
            "ordem": f["ordem"],
            "titulo": f["titulo"],
            "concluido": False,
            "data_alteracao": "",
            "tipos": [],
            "apontamento": "",
        }
    return {
        "fases": fases,
        "snapshot_inicial": None,
        "historico_diffs": [],
        "atualizado_em": "",
    }


def _normalizar_lista_tipos(item: dict[str, Any]) -> list[str]:
    tipos_raw = item.get("tipos")
    resultado: list[str] = []
    if isinstance(tipos_raw, list):
        for t in tipos_raw:
            t_s = _texto_limpo(t)
            t_norm = _MAPA_TIPO_LEGADO.get(t_s, t_s)
            if t_norm and t_norm in TIPOS_APONTAMENTO and t_norm not in resultado:
                resultado.append(t_norm)
    elif item.get("tipo"):
        t_s = _texto_limpo(item.get("tipo"))
        t_norm = _MAPA_TIPO_LEGADO.get(t_s, t_s)
        if t_norm and t_norm in TIPOS_APONTAMENTO:
            resultado.append(t_norm)
    return resultado


def normalizar_apontamentos_dados(raw: Any) -> dict[str, Any]:
    """Garante que apontamentos_dados tenha todas as 7 fases e chaves esperadas."""
    base = estrutura_apontamentos_padrao()
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return base

    dados = raw
    if isinstance(dados, str):
        try:
            dados = json.loads(dados)
        except json.JSONDecodeError:
            return base

    if not isinstance(dados, dict):
        return base

    fases_raw = dados.get("fases")
    if isinstance(fases_raw, dict):
        for f in FASES_APONTAMENTO:
            fid = f["id"]
            item = fases_raw.get(fid)
            if isinstance(item, dict):
                base["fases"][fid] = {
                    "ordem": f["ordem"],
                    "titulo": f["titulo"],
                    "concluido": bool(item.get("concluido", False)),
                    "data_alteracao": _texto_limpo(item.get("data_alteracao")),
                    "tipos": _normalizar_lista_tipos(item),
                    "apontamento": _texto_limpo(item.get("apontamento")),
                }

    if isinstance(dados.get("snapshot_inicial"), dict):
        base["snapshot_inicial"] = dados["snapshot_inicial"]

    if isinstance(dados.get("historico_diffs"), list):
        base["historico_diffs"] = dados["historico_diffs"]

    base["atualizado_em"] = _texto_limpo(dados.get("atualizado_em"))
    return base


def capturar_snapshot_apa(
    apa_row: pd.Series | dict[str, Any],
    df_tecnicas_apa: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Captura o estado atual dos campos da APA e de suas técnicas para comparação futura."""
    campos: dict[str, str] = {}
    for campo in CAMPOS_MONITORADOS_SNAPSHOT:
        val = apa_row.get(campo) if hasattr(apa_row, "get") else None
        campos[campo] = _texto_limpo(val)

    tecnicas: list[dict[str, Any]] = []
    if df_tecnicas_apa is not None and not getattr(df_tecnicas_apa, "empty", True):
        for _, row in df_tecnicas_apa.iterrows():
            tec = _texto_limpo(row.get("TÉCNICAS") or row.get("tecnica"))
            trecho = _texto_limpo(row.get("TRECHO DA TRANSCRIÇÃO") or row.get("trecho_transcricao"))
            atitude = _texto_limpo(row.get("ATITUDE DO CAUSADOR") or row.get("atitude_causador"))
            if tec:
                tecnicas.append({
                    "tecnica": tec,
                    "trecho_transcricao": trecho,
                    "atitude_causador": atitude,
                })

    return {
        "capturado_em": datetime.now().isoformat(timespec="seconds"),
        "id_apa": _texto_limpo(apa_row.get("ID") if hasattr(apa_row, "get") else ""),
        "negociador_principal": _texto_limpo(
            apa_row.get("Negociador Principal") if hasattr(apa_row, "get") else ""
        ),
        "data_ocorrencia": _texto_limpo(
            apa_row.get("Data da ocorrência") if hasattr(apa_row, "get") else ""
        ),
        "campos": campos,
        "tecnicas": tecnicas,
    }


def _classificar_mudanca_campo(antes: str, depois: str) -> str:
    if not antes and depois:
        return "preenchimento_novo"
    if antes and not depois:
        return "remocao"
    if _normalizar_sem_acento(antes) == _normalizar_sem_acento(depois):
        return "correcao_ortografica"
    if _similaridade(antes.lower(), depois.lower()) >= 0.78:
        return "correcao_ortografica"
    return "alteracao_conteudo"


def calcular_diff_antes_depois(
    snapshot_antes: dict[str, Any],
    snapshot_depois: dict[str, Any],
    fase_titulo: str = "",
) -> dict[str, Any]:
    """
    Compara snapshot 'antes' e 'depois' e classifica:
    - Alterações de campos (correcao_ortografica, preenchimento_novo, alteracao_conteudo, remocao)
    - Técnicas não apontadas (adicionadas após revisão)
    - Técnicas trocadas (mesmo/similar trecho, técnica diferente)
    - Correção ortográfica em trecho de técnica
    - Técnicas removidas
    """
    campos_antes = snapshot_antes.get("campos") or {}
    campos_depois = snapshot_depois.get("campos") or {}

    alteracoes_campos: list[dict[str, str]] = []
    for campo in CAMPOS_MONITORADOS_SNAPSHOT:
        v_antes = _texto_limpo(campos_antes.get(campo))
        v_depois = _texto_limpo(campos_depois.get(campo))
        if v_antes != v_depois:
            tipo_m = _classificar_mudanca_campo(v_antes, v_depois)
            alteracoes_campos.append({
                "campo": campo,
                "antes": v_antes[:300],
                "depois": v_depois[:300],
                "tipo_mudanca": tipo_m,
            })

    tec_antes = list(snapshot_antes.get("tecnicas") or [])
    tec_depois = list(snapshot_depois.get("tecnicas") or [])

    usados_antes: set[int] = set()
    usados_depois: set[int] = set()

    # 1) Match exato (mesma técnica e mesmo trecho normalizado)
    for i, ta in enumerate(tec_antes):
        for j, td in enumerate(tec_depois):
            if j in usados_depois:
                continue
            if (
                _normalizar_sem_acento(ta.get("tecnica", "")) == _normalizar_sem_acento(td.get("tecnica", ""))
                and _normalizar_sem_acento(ta.get("trecho_transcricao", "")) == _normalizar_sem_acento(td.get("trecho_transcricao", ""))
            ):
                usados_antes.add(i)
                usados_depois.add(j)
                break

    tecnicas_trocadas: list[dict[str, str]] = []
    correcoes_trecho: list[dict[str, str]] = []

    # 2) Match por similaridade de trecho (técnica trocada ou correção ortográfica de trecho)
    for i, ta in enumerate(tec_antes):
        if i in usados_antes:
            continue
        trecho_a = _texto_limpo(ta.get("trecho_transcricao"))
        melhor_j = None
        melhor_sim = 0.0
        for j, td in enumerate(tec_depois):
            if j in usados_depois:
                continue
            trecho_d = _texto_limpo(td.get("trecho_transcricao"))
            sim = _similaridade(_normalizar_sem_acento(trecho_a), _normalizar_sem_acento(trecho_d))
            if sim >= 0.72 and sim > melhor_sim:
                melhor_sim = sim
                melhor_j = j

        if melhor_j is not None:
            td = tec_depois[melhor_j]
            usados_antes.add(i)
            usados_depois.add(melhor_j)
            nome_a = _texto_limpo(ta.get("tecnica"))
            nome_d = _texto_limpo(td.get("tecnica"))
            if _normalizar_sem_acento(nome_a) != _normalizar_sem_acento(nome_d):
                tecnicas_trocadas.append({
                    "de": nome_a,
                    "para": nome_d,
                    "trecho": _texto_limpo(td.get("trecho_transcricao"))[:200],
                })
            elif trecho_a != _texto_limpo(td.get("trecho_transcricao")):
                correcoes_trecho.append({
                    "tecnica": nome_d,
                    "antes": trecho_a[:200],
                    "depois": _texto_limpo(td.get("trecho_transcricao"))[:200],
                })

    # 3) Técnicas não apontadas inicialmente (novas no "depois")
    tecnicas_nao_apontadas: list[dict[str, str]] = []
    for j, td in enumerate(tec_depois):
        if j not in usados_depois:
            tecnicas_nao_apontadas.append({
                "tecnica": _texto_limpo(td.get("tecnica")),
                "trecho": _texto_limpo(td.get("trecho_transcricao"))[:200],
            })

    # 4) Técnicas removidas
    tecnicas_removidas: list[dict[str, str]] = []
    for i, ta in enumerate(tec_antes):
        if i not in usados_antes:
            tecnicas_removidas.append({
                "tecnica": _texto_limpo(ta.get("tecnica")),
                "trecho": _texto_limpo(ta.get("trecho_transcricao"))[:200],
            })

    tem_diferencas = bool(
        alteracoes_campos
        or tecnicas_trocadas
        or tecnicas_nao_apontadas
        or tecnicas_removidas
        or correcoes_trecho
    )

    return {
        "data_evento": datetime.now().isoformat(timespec="seconds"),
        "fase": fase_titulo or "Revisão",
        "negociador_principal": _texto_limpo(
            snapshot_depois.get("negociador_principal") or snapshot_antes.get("negociador_principal")
        ),
        "data_ocorrencia": _texto_limpo(
            snapshot_depois.get("data_ocorrencia") or snapshot_antes.get("data_ocorrencia")
        ),
        "tem_diferencas": tem_diferencas,
        "alteracoes_campos": alteracoes_campos,
        "tecnicas_trocadas": tecnicas_trocadas,
        "tecnicas_nao_apontadas": tecnicas_nao_apontadas,
        "tecnicas_removidas": tecnicas_removidas,
        "correcoes_trecho": correcoes_trecho,
    }


def analisar_apontamentos_estatisticas(df_quali: pd.DataFrame) -> dict[str, Any]:
    """
    Consolida estatísticas de status (finalizadas vs pendentes) e histórico antes/depois:
    - O que é mais alterado (ortografia, técnicas trocadas, não apontadas, conteúdo)
    - Ranking de técnicas não identificadas pelos negociadores
    - Ranking por negociador principal
    - Testes estatísticos de aleatoriedade vs tendência (Qui-quadrado / Spearman)
    """
    if df_quali is None or df_quali.empty:
        return {
            "total_apas": 0,
            "total_finalizadas": 0,
            "total_pendentes": 0,
            "apas_com_diff": 0,
            "total_fases_apontadas": 0,
            "df_apontamentos_tipos": pd.DataFrame(),
            "df_apontamentos_por_fase": pd.DataFrame(),
            "df_resumo_apontamentos": pd.DataFrame(),
            "df_tipos_alteracao": pd.DataFrame(),
            "df_tecnicas_nao_identificadas": pd.DataFrame(),
            "df_trocas_frequentes": pd.DataFrame(),
            "df_por_negociador": pd.DataFrame(),
            "testes": {},
        }

    status_series = (
        df_quali["Status_APA"].apply(normalizar_status_apa)
        if "Status_APA" in df_quali.columns
        else pd.Series([STATUS_FINALIZADA] * len(df_quali))
    )
    total_apas = len(df_quali)
    total_finalizadas = int((status_series == STATUS_FINALIZADA).sum())
    total_pendentes = int((status_series == STATUS_PENDENTE).sum())

    contagem_tipos: dict[str, int] = {
        "Correção Ortográfica (Campos)": 0,
        "Correção Ortográfica (Trecho)": 0,
        "Técnica Não Apontada": 0,
        "Técnica Trocada": 0,
        "Técnica Removida": 0,
        "Preenchimento Novo": 0,
        "Alteração de Conteúdo": 0,
    }

    tec_nao_identificada: dict[str, dict[str, Any]] = {}
    trocas_pares: dict[tuple[str, str], int] = {}
    por_negociador: dict[str, dict[str, int]] = {}
    serie_temporal_eventos: list[tuple[pd.Timestamp, int]] = []
    apas_com_diff = 0
    total_fases_apontadas = 0
    contagem_tipos_fases: dict[str, int] = {}
    contagem_por_fase: dict[str, int] = {f["titulo"]: 0 for f in FASES_APONTAMENTO}
    registros_apontamentos: list[dict[str, str]] = []

    for _, row in df_quali.iterrows():
        ap_dados = normalizar_apontamentos_dados(row.get("Apontamentos_Dados"))
        id_apa_row = _texto_limpo(row.get("ID")) or "N/D"
        neg_row = _texto_limpo(row.get("Negociador Principal")) or "Não informado"

        for f_meta in FASES_APONTAMENTO:
            f_item = ap_dados["fases"].get(f_meta["id"], {})
            concluido_f = bool(f_item.get("concluido"))
            tipos_f = list(f_item.get("tipos") or [])
            texto_f = _texto_limpo(f_item.get("apontamento"))
            data_f = _texto_limpo(f_item.get("data_alteracao"))
            if concluido_f or texto_f or tipos_f:
                total_fases_apontadas += 1
                contagem_por_fase[f_meta["titulo"]] = contagem_por_fase.get(f_meta["titulo"], 0) + 1
                for t_nome in tipos_f:
                    contagem_tipos_fases[t_nome] = contagem_tipos_fases.get(t_nome, 0) + 1
                registros_apontamentos.append({
                    "APA": id_apa_row,
                    "Negociador": neg_row,
                    "Fase": f_meta["titulo"],
                    "Data": data_f or "N/D",
                    "Tipos": ", ".join(tipos_f) if tipos_f else "Não classificado",
                    "Apontamento": texto_f[:180] if texto_f else "(Sem descrição)",
                })

        diffs = ap_dados.get("historico_diffs") or []
        if not diffs:
            continue

        neg = _texto_limpo(row.get("Negociador Principal")) or "Não informado"
        if neg not in por_negociador:
            por_negociador[neg] = {
                "APAs_Revisadas": 0,
                "Correcoes_Ortograficas": 0,
                "Tecnicas_Nao_Apontadas": 0,
                "Tecnicas_Trocadas": 0,
                "Outras_Alteracoes": 0,
            }

        teve_diff_apa = False
        total_eventos_apa = 0

        for d in diffs:
            if not isinstance(d, dict) or not d.get("tem_diferencas"):
                continue
            teve_diff_apa = True

            for ac in d.get("alteracoes_campos") or []:
                tm = ac.get("tipo_mudanca")
                total_eventos_apa += 1
                if tm == "correcao_ortografica":
                    contagem_tipos["Correção Ortográfica (Campos)"] += 1
                    por_negociador[neg]["Correcoes_Ortograficas"] += 1
                elif tm == "preenchimento_novo":
                    contagem_tipos["Preenchimento Novo"] += 1
                    por_negociador[neg]["Outras_Alteracoes"] += 1
                elif tm == "alteracao_conteudo":
                    contagem_tipos["Alteração de Conteúdo"] += 1
                    por_negociador[neg]["Outras_Alteracoes"] += 1

            for ct in d.get("correcoes_trecho") or []:
                total_eventos_apa += 1
                contagem_tipos["Correção Ortográfica (Trecho)"] += 1
                por_negociador[neg]["Correcoes_Ortograficas"] += 1

            for tn in d.get("tecnicas_nao_apontadas") or []:
                nome = _texto_limpo(tn.get("tecnica")) or "Não especificada"
                total_eventos_apa += 1
                contagem_tipos["Técnica Não Apontada"] += 1
                por_negociador[neg]["Tecnicas_Nao_Apontadas"] += 1
                entry = tec_nao_identificada.setdefault(
                    nome, {"Técnica": nome, "Não Apontada": 0, "Trocada (De)": 0, "Total Falhas": 0}
                )
                entry["Não Apontada"] += 1
                entry["Total Falhas"] += 1

            for tt in d.get("tecnicas_trocadas") or []:
                de_t = _texto_limpo(tt.get("de")) or "?"
                para_t = _texto_limpo(tt.get("para")) or "?"
                total_eventos_apa += 1
                contagem_tipos["Técnica Trocada"] += 1
                por_negociador[neg]["Tecnicas_Trocadas"] += 1
                trocas_pares[(de_t, para_t)] = trocas_pares.get((de_t, para_t), 0) + 1
                entry = tec_nao_identificada.setdefault(
                    para_t, {"Técnica": para_t, "Não Apontada": 0, "Trocada (De)": 0, "Total Falhas": 0}
                )
                entry["Trocada (De)"] += 1
                entry["Total Falhas"] += 1

            for _ in d.get("tecnicas_removidas") or []:
                total_eventos_apa += 1
                contagem_tipos["Técnica Removida"] += 1
                por_negociador[neg]["Outras_Alteracoes"] += 1

        if teve_diff_apa:
            apas_com_diff += 1
            por_negociador[neg]["APAs_Revisadas"] += 1
            dt_oc = pd.to_datetime(row.get("Data da ocorrência"), errors="coerce")
            if pd.notna(dt_oc):
                serie_temporal_eventos.append((dt_oc, total_eventos_apa))

    df_tipos = pd.DataFrame(
        [{"Tipo de Alteração": k, "Quantidade": v} for k, v in contagem_tipos.items() if v > 0]
    )
    if not df_tipos.empty:
        df_tipos = df_tipos.sort_values("Quantidade", ascending=False).reset_index(drop=True)

    df_tec_falhas = pd.DataFrame(list(tec_nao_identificada.values()))
    if not df_tec_falhas.empty:
        df_tec_falhas = df_tec_falhas.sort_values("Total Falhas", ascending=False).reset_index(drop=True)

    df_trocas = pd.DataFrame(
        [{"Técnica Original (De)": k[0], "Técnica Corrigida (Para)": k[1], "Ocorrências": v} for k, v in trocas_pares.items()]
    )
    if not df_trocas.empty:
        df_trocas = df_trocas.sort_values("Ocorrências", ascending=False).reset_index(drop=True)

    df_neg = pd.DataFrame(
        [{"Negociador Principal": k, **v} for k, v in por_negociador.items() if v["APAs_Revisadas"] > 0]
    )
    if not df_neg.empty:
        df_neg["Falhas_Tecnicas_Total"] = df_neg["Tecnicas_Nao_Apontadas"] + df_neg["Tecnicas_Trocadas"]
        df_neg["Media_Falhas_por_APA"] = (df_neg["Falhas_Tecnicas_Total"] / df_neg["APAs_Revisadas"]).round(2)
        df_neg = df_neg.sort_values("Falhas_Tecnicas_Total", ascending=False).reset_index(drop=True)

    # Testes estatísticos (tendência vs aleatoriedade)
    testes: dict[str, Any] = {}

    if not df_tec_falhas.empty and len(df_tec_falhas) >= 2 and df_tec_falhas["Total Falhas"].sum() >= 5:
        chi2_t, p_t = stats.chisquare(df_tec_falhas["Total Falhas"].values)
        testes["tecnicas_aleatoriedade"] = {
            "chi2": round(float(chi2_t), 3),
            "p_valor": round(float(p_t), 4),
            "conclusao": (
                "Há concentração significativa em técnicas específicas (não aleatório)"
                if p_t < 0.05
                else "Distribuição compatível com aleatoriedade entre técnicas (p ≥ 0.05)"
            ),
        }

    if not df_neg.empty and len(df_neg) >= 2 and df_neg["Falhas_Tecnicas_Total"].sum() >= 5:
        # Compara falhas observadas vs esperadas proporcionalmente às APAs revisadas por negociador
        total_f = df_neg["Falhas_Tecnicas_Total"].sum()
        proporcoes = df_neg["APAs_Revisadas"] / df_neg["APAs_Revisadas"].sum()
        esperado = proporcoes * total_f
        if (esperado > 0).all():
            chi2_n, p_n = stats.chisquare(df_neg["Falhas_Tecnicas_Total"].values, f_exp=esperado.values)
            testes["negociadores_aleatoriedade"] = {
                "chi2": round(float(chi2_n), 3),
                "p_valor": round(float(p_n), 4),
                "conclusao": (
                    "Há diferença significativa entre negociadores (algum apresenta maior dificuldade)"
                    if p_n < 0.05
                    else "Variação entre negociadores compatível com aleatoriedade (p ≥ 0.05)"
                ),
            }

    if len(serie_temporal_eventos) >= 4:
        serie_temporal_eventos.sort(key=lambda x: x[0])
        x_ord = [dt.toordinal() for dt, _ in serie_temporal_eventos]
        y_cnt = [cnt for _, cnt in serie_temporal_eventos]
        if len(set(y_cnt)) > 1 and len(set(x_ord)) > 1:
            rho, p_s = stats.spearmanr(x_ord, y_cnt)
            testes["tendencia_temporal"] = {
                "spearman_rho": round(float(rho), 3),
                "p_valor": round(float(p_s), 4),
                "conclusao": (
                    ("Tendência de aumento" if rho > 0 else "Tendência de redução") + " ao longo do tempo (p < 0.05)"
                    if p_s < 0.05
                    else "Sem tendência temporal significativa — comportamento estável/aleatório (p ≥ 0.05)"
                ),
            }

    df_apontamentos_tipos = pd.DataFrame(
        [{"Tipo de Apontamento": k, "Ocorrências": v} for k, v in contagem_tipos_fases.items() if v > 0]
    )
    if not df_apontamentos_tipos.empty:
        total_t = df_apontamentos_tipos["Ocorrências"].sum()
        df_apontamentos_tipos["Percentual (%)"] = (df_apontamentos_tipos["Ocorrências"] / total_t * 100).round(1)
        df_apontamentos_tipos = df_apontamentos_tipos.sort_values("Ocorrências", ascending=False).reset_index(drop=True)

    df_apontamentos_por_fase = pd.DataFrame(
        [{"Fase": k, "Apontamentos": v} for k, v in contagem_por_fase.items() if v > 0]
    )

    df_resumo_apontamentos = pd.DataFrame(registros_apontamentos)

    return {
        "total_apas": total_apas,
        "total_finalizadas": total_finalizadas,
        "total_pendentes": total_pendentes,
        "apas_com_diff": apas_com_diff,
        "total_fases_apontadas": total_fases_apontadas,
        "df_apontamentos_tipos": df_apontamentos_tipos,
        "df_apontamentos_por_fase": df_apontamentos_por_fase,
        "df_resumo_apontamentos": df_resumo_apontamentos,
        "df_tipos_alteracao": df_tipos,
        "df_tecnicas_nao_identificadas": df_tec_falhas,
        "df_trocas_frequentes": df_trocas,
        "df_por_negociador": df_neg,
        "testes": testes,
    }


def gerar_relatorio_treinamento(df_quali: pd.DataFrame) -> str:
    """
    Gera relatório consolidado em Markdown com todas as alterações e apontamentos
    das APAs para identificar as maiores correções e direcionar treinamentos.
    """
    stats = analisar_apontamentos_estatisticas(df_quali)
    agora = datetime.now().strftime("%d/%m/%Y %H:%M")

    linhas: list[str] = [
        "# RELATÓRIO CONSOLIDADO DE APONTAMENTOS E ALTERAÇÕES DE APAs",
        f"*Gerado em {agora} — Delta-Negociação / GATE-PMESP*",
        "",
        "## 1. Panorama Geral",
        f"- **Total de APAs no recorte:** {stats['total_apas']}",
        f"- **APAs Finalizadas:** {stats['total_finalizadas']}",
        f"- **APAs Pendentes de Apontamentos:** {stats['total_pendentes']}",
        f"- **Fases com apontamentos registrados:** {stats['total_fases_apontadas']}",
        f"- **APAs com histórico automático Antes x Depois:** {stats['apas_com_diff']}",
        "",
    ]

    df_ap_tipos = stats.get("df_apontamentos_tipos", pd.DataFrame())
    linhas.append("## 2. Principais Tipos de Apontamentos Registrados")
    if df_ap_tipos.empty:
        linhas.append("- Nenhum tipo de apontamento classificado até o momento.")
    else:
        for _, r in df_ap_tipos.iterrows():
            linhas.append(
                f"- **{r['Tipo de Apontamento']}:** {int(r['Ocorrências'])} ocorrência(s) ({r['Percentual (%)']}%)"
            )
    linhas.append("")

    df_ap_fases = stats.get("df_apontamentos_por_fase", pd.DataFrame())
    linhas.append("## 3. Distribuição por Fase de Revisão")
    if df_ap_fases.empty:
        linhas.append("- Nenhuma fase apontada até o momento.")
    else:
        for _, r in df_ap_fases.iterrows():
            linhas.append(f"- **{r['Fase']}:** {int(r['Apontamentos'])} apontamento(s)")
    linhas.append("")

    df_tipos = stats.get("df_tipos_alteracao", pd.DataFrame())
    linhas.append("## 4. Alterações Reais Detectadas (Antes x Depois)")
    if df_tipos.empty:
        linhas.append("- Ainda não há registros comparativos Antes x Depois neste recorte.")
    else:
        for _, r in df_tipos.iterrows():
            linhas.append(f"- **{r['Tipo de Alteração']}:** {int(r['Quantidade'])}")
    linhas.append("")

    df_tf = stats.get("df_tecnicas_nao_identificadas", pd.DataFrame())
    linhas.append("## 5. Técnicas com Maior Dificuldade de Identificação (Foco de Treinamento)")
    if df_tf.empty:
        linhas.append("- Sem falhas de identificação de técnicas registradas.")
    else:
        for _, r in df_tf.head(10).iterrows():
            linhas.append(
                f"- **{r['Técnica']}:** {int(r['Total Falhas'])} falha(s) "
                f"(Não apontada: {int(r['Não Apontada'])} | Trocada/Discordância: {int(r['Trocada (De)'])})"
            )

    df_tr = stats.get("df_trocas_frequentes", pd.DataFrame())
    if not df_tr.empty:
        linhas.append("")
        linhas.append("### Trocas Mais Frequentes (De → Para)")
        for _, r in df_tr.head(10).iterrows():
            linhas.append(
                f"- `{r['Técnica Original (De)']}` → `{r['Técnica Corrigida (Para)']}` ({int(r['Ocorrências'])}x)"
            )
    linhas.append("")

    df_nf = stats.get("df_por_negociador", pd.DataFrame())
    linhas.append("## 6. Desempenho por Negociador Principal")
    if df_nf.empty:
        linhas.append("- Sem dados comparativos por negociador.")
    else:
        for _, r in df_nf.iterrows():
            linhas.append(
                f"- **{r['Negociador Principal']}:** {int(r['APAs_Revisadas'])} APA(s) revisada(s) | "
                f"Falhas técnicas: {int(r['Falhas_Tecnicas_Total'])} (média {r['Media_Falhas_por_APA']}/APA) | "
                f"Ortografia: {int(r['Correcoes_Ortograficas'])}"
            )
    linhas.append("")

    testes = stats.get("testes") or {}
    linhas.append("## 7. Análise Estatística (Tendência vs. Aleatoriedade)")
    if not testes:
        linhas.append("- Amostra ainda insuficiente para testes estatísticos (mínimo de 5 eventos comparativos).")
    else:
        nomes_map = {
            "tecnicas_aleatoriedade": "Distribuição entre Técnicas",
            "negociadores_aleatoriedade": "Distribuição entre Negociadores",
            "tendencia_temporal": "Tendência Temporal",
        }
        for k, info in testes.items():
            linhas.append(f"- **{nomes_map.get(k, k)}:** {info.get('conclusao')} (`p = {info.get('p_valor')}`)")
    linhas.append("")

    # Direcionamento objetivo para treinamentos
    linhas.append("## 8. Direcionamento Recomendado para Treinamentos")
    recomendacoes: list[str] = []
    if not df_tf.empty:
        top_tecs = ", ".join(df_tf.head(3)["Técnica"].tolist())
        recomendacoes.append(f"Priorizar instrução prática de identificação para as técnicas: **{top_tecs}**.")
    if not df_ap_tipos.empty:
        principal_tipo = df_ap_tipos.iloc[0]["Tipo de Apontamento"]
        recomendacoes.append(f"Principal demanda observada nos apontamentos: **{principal_tipo}**.")
    t_neg = testes.get("negociadores_aleatoriedade")
    if t_neg and t_neg.get("p_valor", 1) < 0.05 and not df_nf.empty:
        neg_top = df_nf.iloc[0]["Negociador Principal"]
        recomendacoes.append(f"Há diferença estatística entre negociadores: avaliar reforço individualizado (maior incidência em **{neg_top}**).")
    elif t_neg:
        recomendacoes.append("A variação entre negociadores é compatível com aleatoriedade: recomenda-se treinamento coletivo/padronização de critérios.")

    if not recomendacoes:
        recomendacoes.append("Continuar registrando apontamentos e comparativos Antes x Depois para consolidar recomendações de treinamento.")
    for rec in recomendacoes:
        linhas.append(f"- {rec}")
    linhas.append("")

    df_res = stats.get("df_resumo_apontamentos", pd.DataFrame())
    linhas.append("## 9. Detalhamento dos Apontamentos Registrados")
    if df_res.empty:
        linhas.append("- Nenhum apontamento textual registrado neste recorte.")
    else:
        for _, r in df_res.iterrows():
            linhas.append(
                f"- **{r['APA']}** | {r['Negociador']} | {r['Fase']} ({r['Data']}) | "
                f"*{r['Tipos']}*: {r['Apontamento']}"
            )

    return "\n".join(linhas)
