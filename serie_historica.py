# ============================================================
# serie_historica.py
# ABA 2: SÉRIE HISTÓRICA — PAINEL (HISTÓRICO)
# Extraído integralmente de app.py
# ============================================================

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
from scipy import stats as sp_stats
from sklearn.preprocessing import StandardScaler
import warnings
warnings.filterwarnings('ignore')

from collections import Counter
from datetime import date

import analise
import apontamentos
import ia_estatistica
import utils


def render_toggle_button(
    label: str,
    session_key: str,
    button_key: str,
    width_ratio: float = 0.6
) -> bool:
    """Renderiza um botão toggle padronizado."""
    if session_key not in st.session_state:
        st.session_state[session_key] = False

    col_btn, col_spacer = st.columns([width_ratio, 1 - width_ratio])
    with col_btn:
        if st.button(label, key=button_key, use_container_width=True):
            st.session_state[session_key] = not st.session_state[session_key]

    return st.session_state[session_key]


def limpar_valor(val):
    if isinstance(val, list): return val[0] if len(val) > 0 else "N/D"
    return str(val) if pd.notna(val) else "N/D"


def somar_tempos_segundos(serie):
    total_s = 0
    for val in serie:
        try:
            if isinstance(val, list): val = val[0]
            if pd.notna(val) and val != "N/D" and val != "":
                total_s += int(float(val))
        except: pass
    h = total_s // 3600
    m = (total_s % 3600) // 60
    return f"{h:02d}h {m:02d}m"


def _resolver_coluna_cluster(df: pd.DataFrame) -> str | None:
    """Localiza a coluna de vínculo da ocorrência (cluster) para bootstrap e GEE."""
    return next(
        (c for c in ("Vinculo_APA", "APA", "ID", "id_apa") if c in df.columns),
        None,
    )


def _calcular_efetividade_tecnicas(
    df_tec_src: pd.DataFrame,
    col_tecnica: str,
    col_reacao: str,
    peso_prior: int = 5,
    n_boot: int = 400,
) -> tuple[pd.DataFrame, dict]:
    """Calcula efetividade por técnica com IC 95% via Cluster Bootstrap (por ocorrência)."""
    df_ef = df_tec_src.copy()
    df_ef["_reacao_num"] = df_ef[col_reacao].apply(utils.normalizar_reacao_atitude)
    df_ef["_tecnica_norm"] = utils.series_tecnica_normalizada(df_ef[col_tecnica])
    df_ef = df_ef.dropna(subset=["_tecnica_norm"])

    if df_ef.empty:
        return pd.DataFrame(), {
            "total_usos": 0, "total_positivas": 0, "total_neutras": 0,
            "total_negativas": 0, "total_inaudivel": 0, "observados_total": 0,
            "score_geral": 0.0, "n_clusters": 0, "chi2_inaudivel_p": None,
        }

    col_cluster = _resolver_coluna_cluster(df_ef)
    if col_cluster:
        df_ef["_cluster_id"] = df_ef[col_cluster].apply(limpar_valor)
    else:
        df_ef["_cluster_id"] = df_ef.index.astype(str)

    total_pos_g = int((df_ef["_reacao_num"] == 1).sum())
    total_neu_g = int((df_ef["_reacao_num"] == 0).sum())
    total_neg_g = int((df_ef["_reacao_num"] == -1).sum())
    total_inaud_g = int(df_ef["_reacao_num"].isna().sum())
    obs_total_g = total_pos_g + total_neu_g + total_neg_g
    score_geral = round(((total_pos_g - total_neg_g) / max(1, obs_total_g)) * 100, 1)

    # Auditoria de viés de ausência (Inaudível vs. Observado entre técnicas com >= 5 usos)
    chi2_inaud_p = None
    try:
        df_inaud_tab = pd.crosstab(df_ef["_tecnica_norm"], df_ef["_reacao_num"].isna())
        if df_inaud_tab.shape[1] == 2 and (df_inaud_tab.sum(axis=1) >= 5).sum() >= 2:
            df_sub = df_inaud_tab[df_inaud_tab.sum(axis=1) >= 5]
            if df_sub.sum().min() > 0:
                _, p_val_inaud, _, _ = sp_stats.chi2_contingency(df_sub)
                chi2_inaud_p = float(p_val_inaud)
    except Exception:
        chi2_inaud_p = None

    # Cluster Bootstrap vetorizado sobre matriz (n_clusters x n_tecnicas)
    df_obs = df_ef[df_ef["_reacao_num"].notna()].copy()
    clusters_unicos = df_obs["_cluster_id"].unique().tolist()
    n_clusters = len(clusters_unicos)
    tecnicas_lista = sorted(df_ef["_tecnica_norm"].unique().tolist())

    ic_map: dict[str, tuple[float | None, float | None]] = {}
    if n_clusters >= 3 and not df_obs.empty:
        c_idx = {c: i for i, c in enumerate(clusters_unicos)}
        t_idx = {t: j for j, t in enumerate(tecnicas_lista)}
        m_obs = np.zeros((n_clusters, len(tecnicas_lista)), dtype=np.float64)
        m_pos = np.zeros((n_clusters, len(tecnicas_lista)), dtype=np.float64)
        m_neg = np.zeros((n_clusters, len(tecnicas_lista)), dtype=np.float64)

        df_obs["_ci"] = df_obs["_cluster_id"].map(c_idx)
        df_obs["_ti"] = df_obs["_tecnica_norm"].map(t_idx)
        df_obs["_is_pos"] = (df_obs["_reacao_num"] == 1).astype(np.float64)
        df_obs["_is_neg"] = (df_obs["_reacao_num"] == -1).astype(np.float64)

        grp_mat = df_obs.groupby(["_ci", "_ti"], as_index=False).agg(
            obs=("_reacao_num", "size"),
            pos=("_is_pos", "sum"),
            neg=("_is_neg", "sum"),
        )
        ci_arr = grp_mat["_ci"].to_numpy(dtype=int)
        ti_arr = grp_mat["_ti"].to_numpy(dtype=int)
        m_obs[ci_arr, ti_arr] = grp_mat["obs"].to_numpy(dtype=np.float64)
        m_pos[ci_arr, ti_arr] = grp_mat["pos"].to_numpy(dtype=np.float64)
        m_neg[ci_arr, ti_arr] = grp_mat["neg"].to_numpy(dtype=np.float64)

        rng = np.random.default_rng(42)
        boot_idx = rng.integers(0, n_clusters, size=(n_boot, n_clusters))
        b_obs = m_obs[boot_idx].sum(axis=1)
        b_pos = m_pos[boot_idx].sum(axis=1)
        b_neg = m_neg[boot_idx].sum(axis=1)

        with np.errstate(divide="ignore", invalid="ignore"):
            b_scores = np.where(b_obs > 0, ((b_pos - b_neg) / b_obs) * 100.0, np.nan)

        for j, tec in enumerate(tecnicas_lista):
            col_b = b_scores[:, j]
            col_b = col_b[~np.isnan(col_b)]
            if len(col_b) >= 20:
                ic_map[tec] = (
                    round(float(np.percentile(col_b, 2.5)), 1),
                    round(float(np.percentile(col_b, 97.5)), 1),
                )
            else:
                ic_map[tec] = (None, None)

    resumo = []
    for tecnica, grupo in df_ef.groupby("_tecnica_norm"):
        total = int(len(grupo))
        positivo = int((grupo["_reacao_num"] == 1).sum())
        neutro = int((grupo["_reacao_num"] == 0).sum())
        negativo = int((grupo["_reacao_num"] == -1).sum())
        inaud = int(grupo["_reacao_num"].isna().sum())
        observados = positivo + neutro + negativo
        n_apas = int(grupo.loc[grupo["_reacao_num"].notna(), "_cluster_id"].nunique())

        if observados > 0:
            score = round(((positivo - negativo) / observados) * 100, 1)
            taxa_pos = round((positivo / observados) * 100, 1)
            taxa_neg = round((negativo / observados) * 100, 1)
            score_ajustado = round(
                ((observados * score) + (peso_prior * score_geral)) / (observados + peso_prior),
                1,
            )
        else:
            score = None
            taxa_pos = None
            taxa_neg = None
            score_ajustado = None

        ic_inf, ic_sup = ic_map.get(tecnica, (None, None))
        consolidada = bool(observados >= 10 and n_apas >= 3)
        rank_ord = ic_inf if (consolidada and ic_inf is not None) else (score_ajustado if score_ajustado is not None else -999.0)

        resumo.append({
            "Técnica": tecnica,
            "Total": total,
            "APAs": n_apas,
            "Observados": observados,
            "Positivas": positivo,
            "Neutras": neutro,
            "Negativas": negativo,
            "Inaudível": inaud,
            "Taxa Pos (%)": taxa_pos,
            "Taxa Neg (%)": taxa_neg,
            "Score": score,
            "Score Ajustado": score_ajustado,
            "IC_Inf": ic_inf,
            "IC_Sup": ic_sup,
            "IC 95%": f"[{ic_inf:+.1f}% a {ic_sup:+.1f}%]" if (ic_inf is not None and ic_sup is not None) else "N/D",
            "Consolidada": consolidada,
            "_rank_ord": rank_ord,
        })

    df_resumo = (
        pd.DataFrame(resumo)
        .sort_values(
            by=["Consolidada", "_rank_ord", "Observados"],
            ascending=[False, False, False],
            na_position="last",
        )
        .drop(columns=["_rank_ord"])
    )
    totais = {
        "total_usos": int(df_resumo["Total"].sum()),
        "total_positivas": total_pos_g,
        "total_neutras": total_neu_g,
        "total_negativas": total_neg_g,
        "total_inaudivel": total_inaud_g,
        "observados_total": obs_total_g,
        "score_geral": score_geral,
        "n_clusters": n_clusters,
        "chi2_inaudivel_p": chi2_inaud_p,
    }
    return df_resumo, totais


def _ajustar_modelo_gee_tecnicas(
    df_tec_src: pd.DataFrame,
    col_tecnica: str,
    col_reacao: str,
) -> tuple[pd.DataFrame | None, dict]:
    """Ajusta GEE Logístico (clusterizado por Vinculo_APA) controlando por Tipologia e Negociador."""
    info: dict = {"status": "ok", "n_obs": 0, "n_clusters": 0, "referencia": None}
    try:
        import statsmodels.api as sm
        import patsy
    except ImportError:
        info["status"] = "dependencia_ausente"
        return None, info

    df_m = df_tec_src.copy()
    df_m["_y"] = (df_m[col_reacao].apply(utils.normalizar_reacao_atitude) == 1).astype(int)
    df_m["_reacao_valid"] = df_m[col_reacao].apply(utils.normalizar_reacao_atitude)
    df_m["_tec"] = utils.series_tecnica_normalizada(df_m[col_tecnica])
    df_m = df_m.dropna(subset=["_reacao_valid", "_tec"]).copy()

    col_cluster = _resolver_coluna_cluster(df_m)
    if not col_cluster:
        info["status"] = "sem_cluster"
        return None, info
    df_m["_cluster"] = df_m[col_cluster].apply(limpar_valor)

    info["n_obs"] = int(len(df_m))
    info["n_clusters"] = int(df_m["_cluster"].nunique())
    if info["n_obs"] < 40 or info["n_clusters"] < 5 or df_m["_y"].nunique() < 2:
        info["status"] = "amostra_insuficiente"
        return None, info

    # Agrupa técnicas com < 10 usos em "Outras (< 10)" para estabilidade do modelo
    cont_tec = df_m["_tec"].value_counts()
    tecs_freq = cont_tec[cont_tec >= 10].index.tolist()
    if len(tecs_freq) < 2:
        info["status"] = "poucas_tecnicas"
        return None, info

    # Técnicas com 100% ou 0% de positivas causam separação perfeita no GEE; reportar separadamente
    medias_y = df_m[df_m["_tec"].isin(tecs_freq)].groupby("_tec")["_y"].mean()
    tecs_sep_100 = [t for t in tecs_freq if medias_y.get(t, 0.5) == 1.0]
    tecs_sep_0 = [t for t in tecs_freq if medias_y.get(t, 0.5) == 0.0]
    tecs_modelaveis = [t for t in tecs_freq if t not in tecs_sep_100 and t not in tecs_sep_0]

    if len(tecs_modelaveis) < 2:
        info["status"] = "poucas_tecnicas"
        return None, info

    ref_tec = tecs_modelaveis[0]  # Técnica modelável mais frequente como referência basal
    info["referencia"] = ref_tec
    df_m["_tec_mod"] = df_m["_tec"].where(df_m["_tec"].isin(tecs_modelaveis), "Outras / Separação")

    # Controles opcionais (agrupa categorias raras com < 15 obs)
    termos_formula = [f"C(_tec_mod, Treatment(reference='{ref_tec}'))"]
    if "Tip_Limpa" in df_m.columns and df_m["Tip_Limpa"].nunique() > 1:
        cont_tip = df_m["Tip_Limpa"].value_counts()
        tips_ok = cont_tip[cont_tip >= 15].index.tolist()
        df_m["_tip_mod"] = df_m["Tip_Limpa"].where(df_m["Tip_Limpa"].isin(tips_ok), "Outras")
        if df_m["_tip_mod"].nunique() > 1:
            termos_formula.append("C(_tip_mod)")

    if "Neg_Limpo" in df_m.columns and df_m["Neg_Limpo"].nunique() > 1:
        cont_neg = df_m["Neg_Limpo"].value_counts()
        negs_ok = cont_neg[cont_neg >= 15].index.tolist()
        df_m["_neg_mod"] = df_m["Neg_Limpo"].where(df_m["Neg_Limpo"].isin(negs_ok), "Outros")
        if df_m["_neg_mod"].nunique() > 1:
            termos_formula.append("C(_neg_mod)")

    df_m = df_m.sort_values("_cluster").reset_index(drop=True)
    res = None
    # Tenta com todos os controles; se houver colinearidade, simplifica para Tipologia apenas
    formulas_tentar = [
        "_y ~ " + " + ".join(termos_formula),
        "_y ~ " + " + ".join([t for t in termos_formula if "_neg_mod" not in t]),
    ]
    for formula in formulas_tentar:
        try:
            y_mat, X_mat = patsy.dmatrices(formula, data=df_m, return_type="dataframe")
            modelo = sm.GEE(
                y_mat,
                X_mat,
                groups=df_m["_cluster"],
                family=sm.families.Binomial(),
                cov_struct=sm.cov_struct.Independence(),
            )
            res = modelo.fit(maxiter=100)
            break
        except Exception:
            res = None

    if res is None:
        info["status"] = "erro_convergencia"
        return None, info

    prefixo = f"C(_tec_mod, Treatment(reference='{ref_tec}'))[T."
    linhas = []
    conf = res.conf_int()
    for nome_param in res.params.index:
        if nome_param.startswith(prefixo):
            tec_nome = nome_param[len(prefixo):-1]
            if tec_nome == "Outras / Separação":
                continue
            coef = float(res.params[nome_param])
            pval = float(res.pvalues[nome_param])
            ci_low, ci_high = float(conf.loc[nome_param, 0]), float(conf.loc[nome_param, 1])
            if abs(coef) > 8:
                or_str = "> 100 (100% pos.)" if coef > 0 else "< 0.01"
                ic_str = "Separação completa"
                or_val = np.nan
            else:
                or_val = round(float(np.exp(coef)), 2)
                or_str = f"{or_val:.2f}x"
                ic_str = f"[{np.exp(ci_low):.2f}x – {np.exp(ci_high):.2f}x]"
            linhas.append({
                "Técnica": tec_nome,
                "Odds Ratio": or_val,
                "Efeito vs. Basal": or_str,
                "IC 95% (OR)": ic_str,
                "p-valor": round(pval, 4),
                "Significativo (p<0.05)": "✅ Sim" if pval < 0.05 else "Não",
            })

    for t_sep in tecs_sep_100:
        linhas.append({
            "Técnica": t_sep,
            "Odds Ratio": np.nan,
            "Efeito vs. Basal": "100% positivas",
            "IC 95% (OR)": "Separação perfeita (OR → ∞)",
            "p-valor": np.nan,
            "Significativo (p<0.05)": "— (100% pos.)",
        })

    if not linhas:
        info["status"] = "sem_resultados"
        return None, info

    df_gee = pd.DataFrame(linhas).sort_values(
        by=["p-valor", "Odds Ratio"],
        ascending=[True, False],
        na_position="last",
    )
    return df_gee, info


def _calcular_metricas_convergencia_serie(df_quali_src: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Calcula convergência temática global (sobre a união dos temas) e cobertura (Jaccard) por APA."""
    col_texto_c = 'TRANSCRIÇÃO DO CAUSADOR'
    col_texto_np = 'TRANSCRIÇÃO DO NEGOCIADOR PRINCIPAL'
    col_id = 'ID' if 'ID' in df_quali_src.columns else None

    registros = []
    n_total = int(len(df_quali_src))
    n_excluidas_texto = 0
    n_sem_temas = 0

    for idx, row in df_quali_src.iterrows():
        raw_c = row.get(col_texto_c)
        raw_np = row.get(col_texto_np)
        txt_c = str(raw_c).strip() if pd.notna(raw_c) else ""
        txt_np = str(raw_np).strip() if pd.notna(raw_np) else ""

        if len(txt_c.split()) <= 5 or len(txt_np.split()) <= 5:
            n_excluidas_texto += 1
            continue

        try:
            temas_c = analise.extrair_temas_unicos(txt_c, resolucao_tipo='desconhecida')
            temas_np = analise.extrair_temas_unicos(txt_np, resolucao_tipo='desconhecida')
        except Exception:
            n_sem_temas += 1
            continue

        if not temas_c and not temas_np:
            n_sem_temas += 1
            continue

        if temas_c and temas_np:
            conv = analise.calcular_convergencia_tematica(temas_c, temas_np)
            n_comp = len(conv.get('temas_compartilhados', []))
            n_exc_c = len(conv.get('temas_exclusivos_causador', []))
            n_exc_np = len(conv.get('temas_exclusivos_negociador', []))
            uniao = n_comp + n_exc_c + n_exc_np
            soma_sim_comp = sum(
                info.get('convergencia', 0.0)
                for info in conv.get('convergencia_por_tema', {}).values()
            )
            conv_global = round(soma_sim_comp / uniao, 1) if uniao > 0 else 0.0
            alinhamento_comuns = float(conv.get('convergencia_geral', 0.0))
            cobertura_jaccard = round((n_comp / uniao) * 100, 1) if uniao > 0 else 0.0
        else:
            # Um dos lados não apresentou temas enquanto o outro apresentou -> convergência 0%
            n_comp = 0
            n_exc_c = len({t['categoria'] for t in temas_c}) if temas_c else 0
            n_exc_np = len({t['categoria'] for t in temas_np}) if temas_np else 0
            conv_global = 0.0
            alinhamento_comuns = 0.0
            cobertura_jaccard = 0.0

        # ── Decomposição Direcional por Tipo (Risco vs. Construtivos) ──
        temas_c_const = [t for t in temas_c if t.get('tipo') != 'risco']
        temas_np_const = [t for t in temas_np if t.get('tipo') != 'risco']
        if temas_c_const and temas_np_const:
            conv_c_obj = analise.calcular_convergencia_tematica(temas_c_const, temas_np_const)
            uniao_const = (
                len(conv_c_obj.get('temas_compartilhados', []))
                + len(conv_c_obj.get('temas_exclusivos_causador', []))
                + len(conv_c_obj.get('temas_exclusivos_negociador', []))
            )
            soma_const = sum(
                info.get('convergencia', 0.0)
                for info in conv_c_obj.get('convergencia_por_tema', {}).values()
            )
            conv_construtiva = round(soma_const / uniao_const, 1) if uniao_const > 0 else 0.0
        elif temas_c_const or temas_np_const:
            conv_construtiva = 0.0
        else:
            conv_construtiva = None

        cats_c_tipo = {t['categoria']: t.get('tipo', 'desconhecido') for t in temas_c}
        cats_np_tipo = {t['categoria']: t.get('tipo', 'desconhecido') for t in temas_np}

        risco_c = {c for c, tp in cats_c_tipo.items() if tp == 'risco'}
        risco_nao_espelhado = {c for c in risco_c if c not in cats_np_tipo}
        np_prot_prog = {c for c, tp in cats_np_tipo.items() if tp in ('protecao', 'progressão')}

        if risco_c:
            redirecionamento_tematico = bool(risco_nao_espelhado and np_prot_prog)
        else:
            redirecionamento_tematico = None

        pontos_cegos = sum(
            1 for c, tp in cats_c_tipo.items()
            if tp in ('contexto', 'protecao') and c not in cats_np_tipo
        )

        apa_id = str(row[col_id]).strip() if col_id and pd.notna(row[col_id]) else f"APA {idx}"
        registros.append({
            'APA': apa_id,
            'Convergencia': conv_global,
            'Convergencia_Construtiva': conv_construtiva,
            'Alinhamento_Comuns': alinhamento_comuns,
            'Cobertura_Jaccard': cobertura_jaccard,
            'Compartilhados': n_comp,
            'So_Causador': n_exc_c,
            'So_Negociador': n_exc_np,
            'Redirecionamento_Tematico': redirecionamento_tematico,
            'Pontos_Cegos': pontos_cegos,
        })

    meta = {
        'n_total_filtro': n_total,
        'n_excluidas_texto': n_excluidas_texto,
        'n_sem_temas': n_sem_temas,
        'n_analisadas': len(registros),
    }
    return pd.DataFrame(registros), meta


def _coluna_data_ocorrencia(df):
    return next(
        (c for c in ("Data da ocorrência", "Data", "DATA", "data_ocorrencia") if c in df.columns),
        None,
    )


def _datas_e_contagem_ocorrencias(df):
    """Retorna (set de dates, Counter por date, nome da coluna) a partir do DataFrame."""
    col = _coluna_data_ocorrencia(df)
    if not col or df is None or df.empty:
        return set(), Counter(), col
    serie = pd.to_datetime(df[col], errors="coerce").dt.date.dropna()
    contagem = Counter(serie.tolist())
    return set(contagem.keys()), contagem, col


def _render_serie_temporal_filtro(contagem_por_dia, key_prefix="hist_serie"):
    """
    Gráfico de série temporal (ocorrências por dia), clicável como filtro de data.
    Clique no ponto/barra seleciona o dia; clique de novo ou Limpar remove o filtro.
    """
    contagem_por_dia = contagem_por_dia or Counter()
    if not contagem_por_dia:
        st.info("Sem datas de ocorrência no recorte atual para montar a série temporal.")
        return

    datas_ord = sorted(contagem_por_dia.keys())
    df_chart = pd.DataFrame({
        "Data": datas_ord,
        "Ocorrências": [contagem_por_dia[d] for d in datas_ord],
        "Label": [d.strftime("%d/%m/%Y") for d in datas_ord],
    })

    data_sel = st.session_state.get("f_data_historico")
    cores = [
        "#FFD700" if (data_sel and d == data_sel) else "#F97A3D"
        for d in datas_ord
    ]
    tamanhos = [
        14 if (data_sel and d == data_sel) else 9
        for d in datas_ord
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df_chart["Data"],
            y=df_chart["Ocorrências"],
            mode="lines+markers",
            name="Ocorrências",
            line=dict(color="#F97A3D", width=2.5, shape="spline"),
            marker=dict(
                size=tamanhos,
                color=cores,
                line=dict(color="#1a1a1a", width=1),
                symbol="circle",
            ),
            fill="tozeroy",
            fillcolor="rgba(249, 122, 61, 0.18)",
            customdata=np.stack(
                [df_chart["Label"], df_chart["Ocorrências"]], axis=-1
            ),
            hovertemplate=(
                "<b>%{customdata[0]}</b><br>"
                "Ocorrências: <b>%{customdata[1]}</b>"
                "<extra></extra>"
            ),
        )
    )
    fig.update_layout(
        title=dict(
            text="Série Temporal de Ocorrências",
            font=dict(color="#FFD700", size=16),
            x=0.0,
        ),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(20,20,20,0.35)",
        font=dict(color="#EEEEEE"),
        margin=dict(l=40, r=20, t=50, b=40),
        height=320,
        xaxis=dict(
            title="Data",
            showgrid=False,
            zeroline=False,
            tickformat="%d/%m/%y",
        ),
        yaxis=dict(
            title="Qtd.",
            showgrid=True,
            gridcolor="rgba(255,255,255,0.08)",
            zeroline=False,
            dtick=1 if df_chart["Ocorrências"].max() <= 8 else None,
        ),
        hovermode="x unified",
    )

    st.caption(
        "Clique em um ponto do gráfico para filtrar pelo dia. "
        "Use **Limpar data** para voltar à série completa."
    )

    col_chart, col_acao = st.columns([5, 1])
    with col_chart:
        try:
            evento = st.plotly_chart(
                fig,
                use_container_width=True,
                on_select="rerun",
                selection_mode="points",
                key=f"{key_prefix}_plot",
            )
        except TypeError:
            # Streamlit antigo sem on_select
            st.plotly_chart(fig, use_container_width=True, key=f"{key_prefix}_plot_fb")
            evento = None

        if evento is not None:
            try:
                pontos = []
                if hasattr(evento, "selection") and evento.selection is not None:
                    pontos = evento.selection.get("points", []) or []
                elif isinstance(evento, dict):
                    pontos = (evento.get("selection") or {}).get("points") or []

                if pontos:
                    p0 = pontos[0]
                    raw_x = p0.get("x")
                    raw_cd = p0.get("customdata")
                    data_clicada = None
                    if raw_cd is not None:
                        label = raw_cd[0] if isinstance(raw_cd, (list, tuple, np.ndarray)) else raw_cd
                        try:
                            data_clicada = pd.to_datetime(str(label), dayfirst=True).date()
                        except Exception:
                            data_clicada = None
                    if data_clicada is None and raw_x is not None:
                        data_clicada = pd.to_datetime(raw_x).date()

                    # Evita loop: só aplica quando a seleção do gráfico muda
                    sig = data_clicada.isoformat() if data_clicada else ""
                    if data_clicada and st.session_state.get(f"{key_prefix}_sel_sig") != sig:
                        st.session_state[f"{key_prefix}_sel_sig"] = sig
                        st.session_state["f_data_historico"] = data_clicada
                        st.rerun()
                else:
                    st.session_state[f"{key_prefix}_sel_sig"] = None
            except Exception:
                pass

    with col_acao:
        st.write("")
        st.write("")
        if st.button("Limpar data", key=f"{key_prefix}_clear", use_container_width=True):
            st.session_state["f_data_historico"] = None
            st.session_state[f"{key_prefix}_sel_sig"] = None
            st.rerun()

        # Atalho / fallback: lista de dias com ocorrência
        opcoes = ["(série completa)"] + [d.strftime("%d/%m/%Y") for d in datas_ord]
        atual = (
            data_sel.strftime("%d/%m/%Y")
            if isinstance(data_sel, date) and data_sel in contagem_por_dia
            else "(série completa)"
        )
        # Mantém o select alinhado ao filtro (ex.: clique no gráfico)
        if st.session_state.get(f"{key_prefix}_select") != atual:
            st.session_state[f"{key_prefix}_select"] = atual

        def _on_escolha_dia():
            escolha = st.session_state.get(f"{key_prefix}_select")
            if escolha == "(série completa)":
                st.session_state["f_data_historico"] = None
                st.session_state[f"{key_prefix}_sel_sig"] = None
            else:
                try:
                    alvo = pd.to_datetime(escolha, dayfirst=True).date()
                except Exception:
                    return
                st.session_state["f_data_historico"] = alvo
                st.session_state[f"{key_prefix}_sel_sig"] = alvo.isoformat()

        st.selectbox(
            "Dia",
            opcoes,
            key=f"{key_prefix}_select",
            label_visibility="collapsed",
            on_change=_on_escolha_dia,
        )

    if data_sel:
        n_sel = contagem_por_dia.get(data_sel, 0)
        st.info(
            f"Filtro de data ativo: **{data_sel.strftime('%d/%m/%Y')}** "
            f"({n_sel} ocorrência(s) neste dia no recorte atual)."
        )


def render_serie_historica(df_quali):
    """
    ABA 2: SÉRIE HISTÓRICA — PAINEL DE ANÁLISE HISTÓRICA
    Gráficos estatísticos + Análise estruturada com IA
    """
    df_tec = st.session_state.get("df_tec", pd.DataFrame())

    st.markdown("### Série Histórica - Negociações GATE")
    st.markdown(
        "<h5 style='color: #f97;'>Filtros por: Negociador, Tipologia, Modalidade e Data (série temporal)</h5>",
        unsafe_allow_html=True,
    )
    
    col_f1, col_f2, col_f3 = st.columns(3)
    with col_f1:
        if 'Neg_Limpo' not in df_quali.columns:
            df_quali['Neg_Limpo'] = df_quali['Negociador Principal'].apply(
                lambda x: x[0] if isinstance(x, list) and len(x) > 0 else (str(x) if pd.notna(x) else 'N/D')
            )

        lista_neg_g = ["Todos"] + sorted(df_quali[df_quali['Neg_Limpo'] != 'N/D']['Neg_Limpo'].unique().tolist())
        filtro_neg_g = st.selectbox("Filtrar por Negociador:", lista_neg_g, key="f_neg_historico")

    with col_f2:
        if 'Tip_Limpa' not in df_quali.columns and 'Tipologia' in df_quali.columns:
            df_quali['Tip_Limpa'] = df_quali['Tipologia'].apply(limpar_valor)
        lista_tip_g = ["Todas"]
        if 'Tip_Limpa' in df_quali.columns:
            lista_tip_g += sorted(df_quali[df_quali['Tip_Limpa'] != 'N/D']['Tip_Limpa'].unique().tolist())
        filtro_tip_g = st.selectbox("Filtrar por Tipologia:", lista_tip_g, key="f_tip_historico")

    with col_f3:
        if 'Mod_Limpa' not in df_quali.columns and 'Modalidade do incidente' in df_quali.columns:
            df_quali['Mod_Limpa'] = df_quali['Modalidade do incidente'].apply(limpar_valor)
        lista_mod_g = ["Todas"]
        if 'Mod_Limpa' in df_quali.columns:
            lista_mod_g += sorted(df_quali[df_quali['Mod_Limpa'] != 'N/D']['Mod_Limpa'].unique().tolist())
        filtro_mod_g = st.selectbox("Filtrar por Modalidade:", lista_mod_g, key="f_mod_historico")

    df_quali_filt = df_quali.copy()
    if filtro_neg_g != "Todos":
        df_quali_filt = df_quali_filt[df_quali_filt['Neg_Limpo'] == filtro_neg_g]
    if filtro_tip_g != "Todas" and 'Tip_Limpa' in df_quali_filt.columns:
        df_quali_filt = df_quali_filt[df_quali_filt['Tip_Limpa'] == filtro_tip_g]
    if filtro_mod_g != "Todas" and 'Mod_Limpa' in df_quali_filt.columns:
        df_quali_filt = df_quali_filt[df_quali_filt['Mod_Limpa'] == filtro_mod_g]

    filtro_status_g = st.segmented_control(
        "Status da APA (Apontamentos):",
        options=["Todas", "Somente Finalizadas", "Pendentes de Apontamentos"],
        default="Todas",
        key="f_status_historico",
    ) or "Todas"
    if filtro_status_g != "Todas":
        status_col = (
            df_quali_filt["Status_APA"].apply(apontamentos.normalizar_status_apa)
            if "Status_APA" in df_quali_filt.columns
            else pd.Series([apontamentos.STATUS_FINALIZADA] * len(df_quali_filt), index=df_quali_filt.index)
        )
        alvo_status = (
            apontamentos.STATUS_PENDENTE
            if filtro_status_g == "Pendentes de Apontamentos"
            else apontamentos.STATUS_FINALIZADA
        )
        df_quali_filt = df_quali_filt[status_col == alvo_status]

    # Série temporal clicável (filtro de data) — recorte Neg/Tip/Mod
    _datas_oca, contagem_dias, col_data_oca = _datas_e_contagem_ocorrencias(df_quali_filt)
    st.markdown("---")
    _render_serie_temporal_filtro(contagem_dias, key_prefix="hist_serie")

    data_filtro = st.session_state.get("f_data_historico")
    if data_filtro and col_data_oca:
        datas_serie = pd.to_datetime(df_quali_filt[col_data_oca], errors="coerce").dt.date
        df_quali_filt = df_quali_filt[datas_serie == data_filtro].copy()
    elif data_filtro and not col_data_oca:
        st.warning("Coluna de data da ocorrência não encontrada — filtro temporal indisponível.")

    st.markdown("---")
    col_m1, col_m2, col_m3 = st.columns(3)
    with col_m1: st.metric("Ocorrências Analisadas", len(df_quali_filt))
    with col_m2: st.metric("Tempo Total de Negociação Real", somar_tempos_segundos(df_quali_filt.get('Tempo de Negociação Real', [])))
    with col_m3: st.metric("Tempo Total de Negociação Tática", somar_tempos_segundos(df_quali_filt.get('Tempo de Negociação Tática', [])))

    st.markdown("---")
    
    # ====
    # NOVOS GRÁFICOS: VISÃO GERAL DA AMOSTRA
    # ====
    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>Visão Geral da Série Histórica</h5>
                    <p style='font-size:1.2rem;color:#ddd;'>
                    Metadados</strong>                 
                    </p>
                    </div>
                    """, unsafe_allow_html=True)
            

    # ── BOTÃO TOGGLE ───────────────────────────────────────────
    col_left, col_center, col_right = st.columns([1, 1, 1])
    with col_center:
        is_visao_geral = render_toggle_button(
            label="✔️ Abrir Visão Geral",
            session_key="analise1_visao_geral",
            button_key="btn_analise1_visao_geral"
        )
    
    st.markdown("---")
    
    if is_visao_geral:
        def gerar_grafico_resumo(df, coluna, titulo):
            """Gera gráfico de rosca (donut) padronizado com o Design System."""
            if coluna not in df.columns: return None
            
            # Limpa listas vazias e formata strings
            serie = df[coluna].apply(lambda x: x[0] if isinstance(x, list) and len(x)>0 else str(x))
            serie = serie[~serie.isin(["N/D", "nan", "", "None"])]
            
            if serie.empty: return None
            
            contagem = serie.value_counts().reset_index()
            contagem.columns = [coluna, 'Frequência']
            # para garantir que a maior fatia pegue a cor mais forte
            contagem = contagem.sort_values('Frequência', ascending=False)

            cores_contraste = ['#FF8C00', '#8B4513', "#A53A00", '#DEB887', "#EBE9E7" ]

            # Criação do Gráfico de Rosca
            fig = px.pie(
                contagem, 
                values='Frequência', 
                names=coluna, 
                title=titulo,
                hole=0.5, # Define o buraco central para transformar em rosca
                color_discrete_sequence=cores_contraste
            )
            
            # Configuração das legendas e rótulos
            fig.update_traces(
                textinfo='value+percent', # Mostra o número absoluto e a porcentagem
                textposition='outside',   # Coloca os números para fora para não poluir
                marker=dict(line=dict(color='#FFFFFF', width=1))
            )
            
            # Layout padronizado
            fig.update_layout(
                paper_bgcolor="rgba(0,0,0,0)", 
                plot_bgcolor="rgba(0,0,0,0)", 
                font_color="#FFF", 
                margin=dict(t=50, b=10, l=10, r=10),
                showlegend=True,
                legend=dict(
                    orientation="h",       # Legenda horizontal
                    yanchor="bottom", 
                    y=-0.3, 
                    xanchor="center", 
                    x=0.5
                )
            )
            return fig

        c_g1, c_g2, c_g3 = st.columns(3)
        
        with c_g1:
            fig_res = gerar_grafico_resumo(df_quali_filt, 'Resolução', 'Resolução do Incidente')
            if fig_res: st.plotly_chart(fig_res, use_container_width=True)
            else: st.info("Sem dados de Resolução para os filtros atuais.")
            
            fig_uni = gerar_grafico_resumo(df_quali_filt, 'Uniforme Usado', 'Uniforme Utilizado')
            if fig_uni: st.plotly_chart(fig_uni, use_container_width=True)
            else: st.info("Sem dados de Uniforme para os filtros atuais.")

        with c_g2:
            fig_trans = gerar_grafico_resumo(df_quali_filt, 'Forma de Transição', 'Forma de Transição')
            if fig_trans: st.plotly_chart(fig_trans, use_container_width=True)
            else: st.info("Sem dados de Transição para os filtros atuais.")
            
            fig_sexo = gerar_grafico_resumo(df_quali_filt, 'Sexo do Causador', 'Sexo do Causador')
            if fig_sexo: st.plotly_chart(fig_sexo, use_container_width=True)
            else: st.info("Sem dados de Sexo para os filtros atuais.")


        with c_g3:
            fig_mod = gerar_grafico_resumo(df_quali_filt, 'Modalidade do incidente', 'Modalidade do incidente')
            if fig_mod: st.plotly_chart(fig_mod, use_container_width=True)
            else: st.info("Sem dados de Modalidade do incidente para os filtros atuais.")
            
            fig_tip = gerar_grafico_resumo(df_quali_filt, 'Tipologia', 'Tipologia')
            if fig_tip: st.plotly_chart(fig_tip, use_container_width=True)
            else: st.info("Sem dados de Tipologia para os filtros atuais.")

        st.markdown("---")



        # ══════════════════════════════════════════════════════════════════════════════
        # SEÇÃO: INFORMAÇÃO LONGITUDINAL
        # ══════════════════════════════════════════════════════════════════════════════

        st.markdown("<h5 style='color: #FFD700;'>✔️ Informação Longitudinal</h5>", unsafe_allow_html=True)
        st.markdown("<p style='color: #aaa; font-size: 0.95rem;'>Como tem evoluído o volume de negociações ao longo do tempo?</p>", unsafe_allow_html=True)

        col_data = next((col for col in ['Data da ocorrência', 'Data', 'DATA'] if col in df_quali_filt.columns), None)
        if col_data:
            df_quali_filt['Data_DT'] = pd.to_datetime(df_quali_filt[col_data], errors='coerce')
            df_time = df_quali_filt.dropna(subset=['Data_DT']).sort_values('Data_DT')
            if not df_time.empty:
                df_time['Mes_Ano'] = df_time['Data_DT'].dt.to_period('M').astype(str)
                df_trend = df_time['Mes_Ano'].value_counts().sort_index().reset_index()
                df_trend.columns = ['Mês', 'Qtd Ocorrências']
                
                st.markdown(
                    f"""
                    **Resumo:** Total de {len(df_time)} ocorrências registradas de {df_trend['Mês'].min()} a {df_trend['Mês'].max()}
                    """
                )
                
                fig_time = px.line(
                    df_trend, 
                    x='Mês', 
                    y='Qtd Ocorrências', 
                    markers=True, 
                    color_discrete_sequence=['#FFD700'],
                    title="Evolução Temporal de Negociações"
                )
                fig_time.update_layout(
                    paper_bgcolor="rgba(0,0,0,0)", 
                    plot_bgcolor="rgba(0,0,0,0)", 
                    font_color="#FFF",
                    hovermode='x unified'
                )
                st.plotly_chart(fig_time, use_container_width=True)
            else: 
                st.info("⚠️ Sem datas válidas nos registros.")
        else: 
            st.info("⚠️ Coluna de Data não encontrada. Adicione uma coluna 'Data' ao seu formulário.")

        st.markdown("---")


    # ============================================================
    # BLOCO: Ranking de Técnicas + Padrões e Correlações
    # ============================================================
    
    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>Ranking e Efetividade das Técnicas Aplicadas</h5>
                    <p style='font-size:1.2rem;color:#ddd;'>
                    Técnicas mais usadas pelos Negociadores e sua Efetividade</strong>                 
                    </p>
                    </div>
                    """, unsafe_allow_html=True)        

    col_left, col_center, col_right = st.columns([1, 1, 1])  
    with col_center:
        is_ranking = render_toggle_button(
            label="✔️ Abrir Ranking de Técnicas",
            session_key="ranking_de_tecnicas_expanded",
            button_key="btn_ranking_tecnicas"
        )

    st.markdown("---")

    if is_ranking:
        df_tec_filt = pd.DataFrame()

        if not df_tec.empty:
            df_tec["Neg_Limpo"] = (
                df_tec["Negociador Principal do incidente crítico"].apply(limpar_valor)
                if "Negociador Principal do incidente crítico" in df_tec.columns
                else "N/D"
            )
            df_tec["Tip_Limpa"] = (
                df_tec["Tipologia do incidente crítico"].apply(limpar_valor)
                if "Tipologia do incidente crítico" in df_tec.columns
                else "N/D"
            )
            df_tec["Mod_Limpa"] = (
                df_tec["Modalidade do incidente crítico"].apply(limpar_valor)
                if "Modalidade do incidente crítico" in df_tec.columns
                else "N/D"
            )

            df_tec_filt = df_tec.copy()
            if filtro_neg_g != "Todos":
                df_tec_filt = df_tec_filt[df_tec_filt["Neg_Limpo"] == filtro_neg_g]
            if filtro_tip_g != "Todas":
                df_tec_filt = df_tec_filt[df_tec_filt["Tip_Limpa"] == filtro_tip_g]
            if filtro_mod_g != "Todas":
                df_tec_filt = df_tec_filt[df_tec_filt["Mod_Limpa"] == filtro_mod_g]

        # ----------------------------------------------------------
        # Ranking visual
        # ----------------------------------------------------------
        if not df_tec_filt.empty:
            col_t = next(
                (
                    col
                    for col in ["TÉCNICAS", "TECNICAS", "TÉCNICA", "TECNICA"]
                    if col in df_tec_filt.columns
                ),
                None,
            )
            if col_t:
                # Unifica variantes (espaços, plural/singular, caixa) e remove placeholders
                serie_tec = utils.series_tecnica_normalizada(df_tec_filt[col_t]).dropna()
                freq_global = serie_tec.value_counts().reset_index()
                freq_global.columns = ["Técnica", "Vezes Utilizada"]

                c_tab, c_tree = st.columns([1, 2])
                with c_tab:
                    st.dataframe(freq_global, use_container_width=True, hide_index=True)
                with c_tree:
                    fig_g = px.treemap(
                        freq_global,
                        path=["Técnica"],
                        values="Vezes Utilizada",
                        color="Vezes Utilizada",
                        color_continuous_scale="Oranges",
                    )
                    fig_g.update_layout(
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        font_color="#FFF",
                        margin=dict(t=0, l=0, r=0, b=0),
                    )
                    st.plotly_chart(fig_g, use_container_width=True)
            else:
                st.warning("Coluna 'TÉCNICAS' não encontrada.")
        else:
            st.info("Nenhuma técnica encontrada para os filtros selecionados.")

        st.markdown("---")


        #NOVAS ANALISES 21MAI

                    
        # ============================================================
        # ANÁLISE 4: EFETIVIDADE DAS TÉCNICAS (SÉRIE HISTÓRICA)
        # ============================================================

        st.markdown("<h5 style='color: #FFD700;'>Efetividade das Técnicas</h5>", unsafe_allow_html=True)

        col_left, col_center, col_right = st.columns([1, 1, 1])
        with col_center:
            is_Efetividade_Técnicas = render_toggle_button(
                label="✔️ Abrir Efetividade das Técnicas",
                session_key="Efetividade_Técnicas",
                button_key="btn_Efetividade_Técnicas"
            )

        st.markdown("---")

        if is_Efetividade_Técnicas:
            if not df_tec_filt.empty:
                col_tecnica = next(
                    (col for col in ['TÉCNICAS', 'TECNICAS', 'TÉCNICA', 'TECNICA'] if col in df_tec_filt.columns),
                    None,
                )
                col_reacao = next(
                    (col for col in df_tec_filt.columns if 'ATITUDE' in col.upper()),
                    None,
                )

                if col_tecnica and col_reacao:
                    df_resumo_tec, totais_ef = _calcular_efetividade_tecnicas(
                        df_tec_filt, col_tecnica, col_reacao
                    )

                    if df_resumo_tec.empty:
                        st.info("⚠️ Nenhuma técnica válida encontrada para calcular efetividade.")
                    else:
                        # ── SCORECARD GERAL ───────────────────────────────────
                        st.markdown("### ✔️ Resumo Geral")

                        total_usos = totais_ef["total_usos"]
                        total_positivo = totais_ef["total_positivas"]
                        total_negativo = totais_ef["total_negativas"]
                        total_inaud = totais_ef["total_inaudivel"]
                        observados_total = totais_ef["observados_total"]
                        score_geral = totais_ef["score_geral"]
                        pct_pos = (total_positivo / observados_total * 100) if observados_total > 0 else 0.0
                        pct_neg = (total_negativo / observados_total * 100) if observados_total > 0 else 0.0

                        col_eg1, col_eg2, col_eg3, col_eg4 = st.columns(4)
                        with col_eg1:
                            st.metric(
                                'Total de Usos',
                                total_usos,
                                delta=f"{observados_total} obs. | {total_inaud} inaud.",
                                delta_color="off",
                                help="Usos totais registrados (observados com reação + inaudíveis/N/D).",
                            )
                        with col_eg2:
                            st.metric(
                                'Positivas',
                                total_positivo,
                                delta=f"{pct_pos:.1f}% das observadas",
                                delta_color="off",
                            )
                        with col_eg3:
                            st.metric(
                                'Negativas',
                                total_negativo,
                                delta=f"{pct_neg:.1f}% das observadas",
                                delta_color="off",
                            )
                        with col_eg4:
                            st.metric(
                                'Score Geral',
                                f'{score_geral:+.1f}%',
                                help="Saldo líquido: (Positivas - Negativas) ÷ Reações Observadas × 100.",
                            )

                        # ── TABELA + GRÁFICO ──────────────────────────────────
                        st.markdown("### ✔️ Efetividade por Técnica (Evidência Consolidada)")

                        df_cons = df_resumo_tec[df_resumo_tec["Consolidada"]].copy()
                        df_expl = df_resumo_tec[~df_resumo_tec["Consolidada"]].copy()
                        df_tabela_main = df_cons if not df_cons.empty else df_resumo_tec

                        col_ef1, col_ef2 = st.columns([1.25, 1.75])

                        with col_ef1:
                            if df_cons.empty:
                                st.caption("ℹ️ Nenhuma técnica atingiu ≥ 10 observações em ≥ 3 APAs neste filtro; exibindo todas.")
                            else:
                                st.caption(
                                    f"Exibindo **{len(df_cons)}** técnicas consolidadas (≥ 10 obs. e ≥ 3 APAs), "
                                    f"ordenadas pelo limite inferior do IC 95% ({totais_ef['n_clusters']} ocorrências)."
                                )
                            st.dataframe(
                                df_tabela_main[
                                    ['Técnica', 'APAs', 'Observados', 'Taxa Pos (%)', 'Taxa Neg (%)', 'Score', 'IC 95%']
                                ],
                                use_container_width=True,
                                hide_index=True,
                                column_config={
                                    "Taxa Pos (%)": st.column_config.NumberColumn("Positivas (%)", format="%.1f%%"),
                                    "Taxa Neg (%)": st.column_config.NumberColumn("Negativas (%)", format="%.1f%%"),
                                    "Score": st.column_config.NumberColumn("Score (%)", format="%+.1f%%"),
                                    "IC 95%": st.column_config.TextColumn(
                                        "IC 95% (Cluster)",
                                        help="Intervalo de Confiança 95% calculado por Cluster Bootstrap (reamostrando ocorrências inteiras).",
                                    ),
                                },
                            )

                        with col_ef2:
                            # ── GRÁFICO BARRAS EMPILHADAS ──
                            tecnicas  = df_resumo_tec["Técnica"].tolist()
                            positivos = df_resumo_tec["Positivas"].tolist()
                            neutros   = df_resumo_tec["Neutras"].tolist()
                            negativos = df_resumo_tec["Negativas"].tolist()

                            fig_barras = go.Figure()

                            fig_barras.add_trace(go.Bar(
                                name="🟢 Positiva",
                                x=tecnicas, y=positivos,
                                marker_color="#10b981"
                            ))
                            fig_barras.add_trace(go.Bar(
                                name="⚪ Neutra",
                                x=tecnicas, y=neutros,
                                marker_color="#6b7280"
                            ))
                            fig_barras.add_trace(go.Bar(
                                name="🔴 Negativa",
                                x=tecnicas, y=negativos,
                                marker_color="#ef4444"
                            ))

                            fig_barras.update_layout(
                                barmode="stack",
                                paper_bgcolor="rgba(0,0,0,0)",
                                plot_bgcolor="rgba(0,0,0,0)",
                                font=dict(color="#fff"),
                                legend=dict(
                                    font=dict(color="#fff"),
                                    bgcolor="rgba(0,0,0,0.4)"
                                ),
                                xaxis=dict(tickfont=dict(color="#FFD700"), gridcolor="#333"),
                                yaxis=dict(tickfont=dict(color="#aaa"), gridcolor="#333", title="Reações observadas"),
                                height=420,
                                margin=dict(t=20, b=120, l=40, r=40)
                            )

                            st.plotly_chart(fig_barras, use_container_width=True)

                        if not df_expl.empty and not df_cons.empty:
                            with st.expander(f"🔎 Técnicas de baixa amostragem / exploratórias ({len(df_expl)} com < 10 obs. ou < 3 APAs)", expanded=False):
                                st.caption("Estas técnicas têm poucos registros ou poucas ocorrências para ranqueamento confiável:")
                                st.dataframe(
                                    df_expl[
                                        ['Técnica', 'APAs', 'Observados', 'Positivas', 'Negativas', 'Inaudível', 'Score']
                                    ],
                                    use_container_width=True,
                                    hide_index=True,
                                    column_config={
                                        "Score": st.column_config.NumberColumn("Score (%)", format="%+.1f%%"),
                                    },
                                )

                        # ── VALIDAÇÃO ESTATÍSTICA CONTROLADA (GEE) & AUDITORIA ───
                        st.markdown("---")
                        st.markdown("### 🧪 Validação Estatística Controlada (GEE Clusterizado por Ocorrência)")

                        df_gee, info_gee = _ajustar_modelo_gee_tecnicas(df_tec_filt, col_tecnica, col_reacao)
                        if df_gee is not None and not df_gee.empty:
                            st.caption(
                                f"Modelo GEE Logístico (N = {info_gee['n_obs']} aplicações em {info_gee['n_clusters']} ocorrências), "
                                f"controlando por Tipologia e Negociador. **Referência basal:** `{info_gee['referencia']}`."
                            )
                            st.dataframe(
                                df_gee[['Técnica', 'Efeito vs. Basal', 'IC 95% (OR)', 'p-valor', 'Significativo (p<0.05)']],
                                use_container_width=True,
                                hide_index=True,
                                column_config={
                                    "p-valor": st.column_config.NumberColumn("p-valor", format="%.4f"),
                                },
                            )
                        else:
                            st.info(
                                "ℹ️ Amostra insuficiente no filtro atual para ajustar o modelo GEE multivariado "
                                "(requer ≥ 40 reações observadas em ≥ 5 ocorrências e ≥ 2 técnicas com ≥ 10 usos)."
                            )

                        # Auditoria de Inaudível (viés de ausência)
                        p_inaud = totais_ef.get("chi2_inaudivel_p")
                        if p_inaud is not None:
                            if p_inaud < 0.05:
                                st.warning(
                                    f"⚠️ **Auditoria de dados ausentes (Inaudível):** o teste χ² indicou diferença significativa "
                                    f"na taxa de inaudíveis entre técnicas (p = {p_inaud:.4f}). Pode haver viés de seleção nos áudios."
                                )
                            else:
                                st.caption(
                                    f"✔️ Auditoria de dados ausentes (Inaudível): sem evidência de concentração por técnica "
                                    f"(χ² p = {p_inaud:.4f})."
                                )

                        # Estratificação rápida por Tipologia
                        if "Tip_Limpa" in df_tec_filt.columns and df_tec_filt["Tip_Limpa"].nunique() > 1:
                            with st.expander("📊 Estratificação por Tipologia do Incidente", expanded=False):
                                st.caption(
                                    "Cada tipo de crise tem um nível próprio de tensão. Selecione uma tipologia para observar "
                                    "se o comportamento das técnicas muda nesse contexto (observe sempre a coluna **Observados** e **APAs**)."
                                )
                                tips_disp = sorted([t for t in df_tec_filt["Tip_Limpa"].unique() if t != "N/D"])
                                if tips_disp:
                                    tip_sel = st.selectbox(
                                        "Filtrar tipologia para inspeção:",
                                        options=tips_disp,
                                        key="sel_tip_efetividade_strat",
                                    )
                                    df_tip_sub = df_tec_filt[df_tec_filt["Tip_Limpa"] == tip_sel]
                                    df_res_tip, tot_tip = _calcular_efetividade_tecnicas(
                                        df_tip_sub, col_tecnica, col_reacao
                                    )
                                    if not df_res_tip.empty:
                                        st.caption(
                                            f"**{tip_sel}:** {tot_tip['observados_total']} obs. em {tot_tip['n_clusters']} APAs "
                                            f"| Score Geral: {tot_tip['score_geral']:+.1f}%"
                                        )
                                        st.dataframe(
                                            df_res_tip[['Técnica', 'APAs', 'Observados', 'Taxa Pos (%)', 'Taxa Neg (%)', 'Score']],
                                            use_container_width=True,
                                            hide_index=True,
                                            column_config={
                                                "Taxa Pos (%)": st.column_config.NumberColumn("Positivas (%)", format="%.1f%%"),
                                                "Taxa Neg (%)": st.column_config.NumberColumn("Negativas (%)", format="%.1f%%"),
                                                "Score": st.column_config.NumberColumn("Score (%)", format="%+.1f%%"),
                                            },
                                        )

                        # ── LEITURA EXPLICATIVA ───────────────────────────────
                        st.markdown("---")
                        st.markdown("### ✔️ Leitura Explicativa")

                        df_com_score = df_cons[df_cons["Score"].notna()] if not df_cons.empty else df_resumo_tec[
                            df_resumo_tec["Score"].notna() & (df_resumo_tec["Observados"] >= 2)
                        ]
                        criterio_txt = "Consolidada (N ≥ 10, ≥ 3 APAs)" if not df_cons.empty else "Amostra disponível"

                        if not df_com_score.empty:
                            melhor = df_com_score.iloc[0]
                            txt_melhor = (
                                f"✅ <strong>Maior piso estatístico ({criterio_txt}):</strong> {melhor['Técnica']} "
                                f"— Score {melhor['Score']:+.1f}% (IC 95%: {melhor['IC 95%']}) · "
                                f"{melhor['Taxa Pos (%)']:.1f}% pos. / {melhor['Taxa Neg (%)']:.1f}% neg. em {int(melhor['Observados'])} obs. ({int(melhor['APAs'])} APAs)"
                            )
                            st.markdown(f"""
                            <div style='background:rgba(16,185,129,0.08);padding:12px;border-radius:8px;border-left:3px solid #10b981;margin-bottom:10px;'>
                            <p style='color:#ddd;font-size:0.9rem;margin:0;'>{txt_melhor}</p>
                            </div>
                            """, unsafe_allow_html=True)

                            pior = df_com_score.sort_values(by=["Taxa Neg (%)", "Score"], ascending=[False, True]).iloc[0]
                            txt_pior = (
                                f"⚠️ <strong>Maior taxa de reação negativa ({criterio_txt}):</strong> {pior['Técnica']} "
                                f"— {pior['Taxa Neg (%)']:.1f}% negativas (Score {pior['Score']:+.1f}%, IC 95%: {pior['IC 95%']}) em {int(pior['Observados'])} obs."
                            )
                            st.markdown(f"""
                            <div style='background:rgba(239,68,68,0.08);padding:12px;border-radius:8px;border-left:3px solid #ef4444;margin-bottom:10px;'>
                            <p style='color:#ddd;font-size:0.9rem;margin:0;'>{txt_pior}</p>
                            </div>
                            """, unsafe_allow_html=True)

                        # Explicação clara da Validação Estatística Controlada (GEE) e Estratificação
                        if df_gee is not None and not df_gee.empty:
                            ref_nome = info_gee.get("referencia", "referência basal")
                            df_sig = df_gee[df_gee["p-valor"].notna() & (df_gee["p-valor"] < 0.05)]
                            tecs_100 = df_gee[df_gee["Efeito vs. Basal"] == "100% positivas"]["Técnica"].tolist()
                            if not df_sig.empty:
                                itens_sig = []
                                for _, r_sig in df_sig.iterrows():
                                    or_v = r_sig["Odds Ratio"]
                                    if pd.notna(or_v):
                                        if or_v >= 1.0:
                                            pct_diff = (or_v - 1.0) * 100
                                            itens_sig.append(
                                                f"**{r_sig['Técnica']}** teve **{or_v:.2f}x** a chance de gerar reação positiva (+{pct_diff:.0f}%, p = {r_sig['p-valor']:.4f})"
                                            )
                                        else:
                                            pct_diff = (1.0 - or_v) * 100
                                            itens_sig.append(
                                                f"**{r_sig['Técnica']}** teve **{or_v:.2f}x** a chance de gerar reação positiva (−{pct_diff:.0f}%, p = {r_sig['p-valor']:.4f})"
                                            )
                                extra_100 = (
                                    f" Além disso, **{', '.join(tecs_100)}** tiveram 100% de reações positivas (por não terem falhas registradas, o modelo não estima um multiplicador exato)."
                                    if tecs_100
                                    else ""
                                )
                                txt_gee_resumo = (
                                    f"No dia a dia, uma técnica pode parecer melhor apenas por ter sido usada em crises mais brandas ou por um negociador específico. "
                                    f"Para evitar essa distorção, esta validação coloca todas as técnicas em **pé de igualdade** (mesmo tipo de crise e mesmo negociador) e as compara com **`{ref_nome}`** (a mais usada): "
                                    + "; ".join(itens_sig) + "." + extra_100 + " "
                                    "As demais técnicas (`p ≥ 0,05`) ainda têm margem de incerteza ampla — ou seja, mostram tendência, mas precisam de mais registros para confirmação."
                                )
                            else:
                                txt_gee_resumo = (
                                    f"Colocando as técnicas em **pé de igualdade** (mesmo tipo de crise e mesmo negociador) em relação à **`{ref_nome}`**, "
                                    "nenhuma técnica apresentou diferença estatisticamente confirmada (`p < 0,05`) — as variações observadas ainda podem ser efeito do tamanho da amostra."
                                )
                        else:
                            txt_gee_resumo = (
                                "A comparação controlada entre técnicas (descontando tipo de crise e negociador) requer mais registros neste filtro para gerar resultado estatístico."
                            )

                        st.markdown(f"""
                        **🧪 O que mostra a Validação Estatística Controlada:**  
                        {txt_gee_resumo}

                        **📊 Como ler a Estratificação por Tipologia do Incidente:**  
                        Uma mesma técnica pode funcionar muito bem em um tipo de crise e gerar resistência em outro. Ao selecionar uma tipologia acima, observe:
                        - **Positivas (%) vs. Negativas (%):** se a técnica mantém alta taxa positiva e baixa taxa negativa naquele cenário específico;
                        - **Volume (`Observados` e `APAs`):** dê mais peso a técnicas com **≥ 10 observações em ≥ 3 APAs** — resultados com apenas **1 ou 2 usos** em uma única APA são indícios iniciais, não um padrão consolidado.
                        """)

                        with st.expander("📘 Como interpretar estes resultados e ler o gráfico (guia rápido)", expanded=False):
                            st.markdown("""
**1. Por que separamos "Positivas (%)" e "Negativas (%)" além do Score?**  
- **Positivas (%):** mostra com que frequência a técnica gerou reação favorável.
- **Negativas (%):** mostra o risco de a técnica gerar resistência ou atrito.
- **Score (%):** é o saldo líquido `(Positivas - Negativas) ÷ Observadas × 100`.

**2. O que é o "IC 95% (Cluster)" e por que técnicas com 2 usos não ficam mais no topo?**  
- Várias aplicações acontecem dentro da **mesma ocorrência (APA)**. O **IC 95% (Cluster)** calcula a margem de erro respeitando que cada ocorrência é um grupo fechado.
- Só entram na tabela principal as técnicas **consolidadas** (`≥ 10` observações e `≥ 3` ocorrências diferentes), ordenadas pelo **piso de confiança** (limite inferior do IC 95%). Técnicas raras ficam separadas no expander de baixa amostragem.

**3. O que mostra o Modelo GEE (Validação Estatística Controlada)?**  
- Ele compara cada técnica com a técnica mais frequente (**referência basal**), descontando o efeito do **tipo de crise (Tipologia)** e de **quem negociou**.
- **Odds Ratio > 1,0x com `p < 0,05`:** indica evidência estatística de que a técnica aumenta a chance de reação positiva mesmo dentro da mesma tipologia e independente do negociador.

**4. Como ler o gráfico de barras empilhadas:**  
- Cada **barra vertical** é uma técnica; a **altura** mostra quantas vezes teve reação observada.
- 🟢 **Verde** = positiva | ⚪ **Cinza** = neutra | 🔴 **Vermelha** = negativa.
                            """)

                else:
                    st.warning("⚠️ Colunas necessárias não encontradas (TÉCNICAS e ATITUDE).")
            else:
                st.info("⚠️ Nenhuma técnica encontrada para os filtros selecionados.")

        st.markdown("---")

        
    # ============================================================
    # ANÁLISE: CONVERGÊNCIA TEMÁTICA (COM AUDITORIA ESTATÍSTICA)
    # ============================================================
    
    # ============================================================
    # FUNÇÕES AUXILIARES DE AUDITORIA ESTATÍSTICA
    # ============================================================

    def calcular_intervalo_confianca_95(dados):
        """
        Calcula o Intervalo de Confiança 95% (IC 95%)
        """
        n = len(dados)
        media = float(np.mean(dados)) if n > 0 else 0.0
        if n < 2:
            return {
                'media': media,
                'limite_inferior': media,
                'limite_superior': media,
                'margem_erro': 0.0,
                'erro_padrao': 0.0
            }
        dp = float(np.std(dados, ddof=1))
        erro_padrao = dp / np.sqrt(n)
        t_critico = float(sp_stats.t.ppf(0.975, df=n-1))
        margem = t_critico * erro_padrao
        return {
            'media': media,
            'limite_inferior': media - margem,
            'limite_superior': media + margem,
            'margem_erro': margem,
            'erro_padrao': erro_padrao
        }

    def testar_normalidade_shapiro(dados):
        """
        Teste de Normalidade (Shapiro-Wilk)
        """
        if len(dados) < 3:
            return {
                'p_value': None,
                'eh_normal': None,
                'interpretacao': 'ℹ️ Amostra insuficiente (mín. 3 APAs para Shapiro-Wilk)'
            }
        _, p_value = sp_stats.shapiro(dados)
        return {
            'p_value': float(p_value),
            'eh_normal': bool(p_value > 0.05),
            'interpretacao': (
                '✅ Aproximadamente normal (dados bem distribuídos)' 
                if p_value > 0.05 
                else '⚠️ Não é normal (dados concentrados em alguns valores ou assimétricos)'
            )
        }

    def calcular_coeficiente_variacao(dados):
        """
        Coeficiente de Variação (CV)
        """
        if len(dados) < 2:
            return {
                'valor': 0.0,
                'status': 'ℹ️ Amostra insuficiente (N < 2)',
                'interpretacao': 'Necessário ao menos 2 APAs para medir dispersão.'
            }
        media = float(np.mean(dados))
        dp = float(np.std(dados, ddof=1))
        cv = (dp / media) * 100 if media != 0 else 0.0
        
        if cv < 15:
            status = '✅ Baixa variabilidade (dados consistentes)'
        elif cv < 30:
            status = '⚠️ Moderada variabilidade'
        else:
            status = '🔴 Alta variabilidade (dados muito diferentes entre si)'
        
        return {
            'valor': cv,
            'status': status,
            'interpretacao': f'Para cada 100% da média, há ±{cv:.1f}% de dispersão'
        }

    def detectar_outliers_iqr(dados):
        """
        Detecção de Outliers usando Intervalo Interquartil (IQR)
        """
        if len(dados) < 4:
            return {
                'tem_outliers': False,
                'quantidade': 0,
                'valores': [],
                'limite_inferior': float(np.min(dados)) if len(dados) > 0 else 0.0,
                'limite_superior': float(np.max(dados)) if len(dados) > 0 else 0.0,
            }
        Q1 = float(np.percentile(dados, 25))
        Q3 = float(np.percentile(dados, 75))
        IQR = Q3 - Q1
        limite_inferior = Q1 - 1.5 * IQR
        limite_superior = Q3 + 1.5 * IQR
        outliers = [x for x in dados if x < limite_inferior or x > limite_superior]
        return {
            'tem_outliers': len(outliers) > 0,
            'quantidade': len(outliers),
            'valores': outliers,
            'limite_inferior': limite_inferior,
            'limite_superior': limite_superior
        }

    def validar_robustez_amostral(n):
        """
        Valida se o tamanho da amostra é suficiente para análises robustas
        
        Em linguagem leiga: "Temos dados suficientes para confiar nessa análise?"
        """
        recomendacao_minima = 30
        
        if n < 10:
            nivel = '🔴 EXPLORATÓRIA'
            descricao = 'Use apenas para identificar padrões iniciais. NÃO recomendado para decisões críticas.'
            confianca = 'Muito baixa'
        elif n < 20:
            nivel = '🟡 PRELIMINAR'
            descricao = 'Útil para direções iniciais, mas colete mais dados para conclusões sólidas.'
            confianca = 'Baixa a média'
        elif n < 30:
            nivel = '🟡 ACEITÁVEL'
            descricao = 'Moderadamente confiável. Idealmente, chegue a 30+ observações.'
            confianca = 'Média'
        else:
            nivel = '✅ ROBUSTA'
            descricao = 'Altamente confiável para decisões operacionais.'
            confianca = 'Alta'
        
        return {
            'nivel': nivel,
            'descricao': descricao,
            'confianca': confianca,
            'percentual_recomendacao': (n / recomendacao_minima) * 100,
            'deficit': max(0, recomendacao_minima - n)
        }

    # ============================================================
    # BLOCO PRINCIPAL: CONVERGÊNCIA TEMÁTICA COM AUDITORIA
    # ============================================================

    st.markdown("""
        <div class='info-card'>
        <h5 style='color: #FFD700; margin-top: 0;'>
        Convergência Temática: Quanto de sincronização temática existe entre negociador e causador
        </h5>
        <p style='font-size:1.2rem;color:#ddd;'>
        Análise descritiva da média de convergência temática com validação estatística
        </p>
        </div>
        """, unsafe_allow_html=True)

    # ── BOTÃO TOGGLE ───────────────────────────────────────────
    col_left, col_center, col_right = st.columns([1, 1, 1])
    with col_center:
        is_convergencia = render_toggle_button(
            label="✔️ Abrir Convergência Temática",
            session_key="analise5_convergencia_tematica",
            button_key="btn_analise5_convergencia_tematica"
        )

    st.markdown("---")

    if is_convergencia:

        if not df_quali_filt.empty:
            col_texto_c = 'TRANSCRIÇÃO DO CAUSADOR'
            col_texto_np = 'TRANSCRIÇÃO DO NEGOCIADOR PRINCIPAL'
            
            if col_texto_c in df_quali_filt.columns and col_texto_np in df_quali_filt.columns:
                try:
                    df_conv_agg, meta_conv = _calcular_metricas_convergencia_serie(df_quali_filt)

                    if not df_conv_agg.empty:
                        dados_convergencia = df_conv_agg['Convergencia'].values
                        n_amostras = int(len(dados_convergencia))
                        n_excluidas = meta_conv['n_excluidas_texto'] + meta_conv['n_sem_temas']

                        # Estatísticas básicas
                        media_conv = float(df_conv_agg['Convergencia'].mean())
                        mediana_conv = float(df_conv_agg['Convergencia'].median())
                        dp_conv = float(df_conv_agg['Convergencia'].std(ddof=1)) if n_amostras > 1 else 0.0
                        q1_conv = float(np.percentile(dados_convergencia, 25))
                        q3_conv = float(np.percentile(dados_convergencia, 75))
                        min_conv = float(df_conv_agg['Convergencia'].min())
                        max_conv = float(df_conv_agg['Convergencia'].max())
                        amplitude = max_conv - min_conv

                        media_alinhamento = float(df_conv_agg['Alinhamento_Comuns'].mean())
                        media_jaccard = float(df_conv_agg['Cobertura_Jaccard'].mean())
                        media_compartilhados = float(df_conv_agg['Compartilhados'].mean())

                        serie_const = df_conv_agg['Convergencia_Construtiva'].dropna()
                        media_construtiva = float(serie_const.mean()) if not serie_const.empty else 0.0
                        serie_redir = df_conv_agg['Redirecionamento_Tematico'].dropna()
                        n_com_risco = int(len(serie_redir))
                        n_redir = int(serie_redir.sum()) if n_com_risco > 0 else 0
                        taxa_redirecionamento = (n_redir / n_com_risco * 100) if n_com_risco > 0 else None
                        media_pontos_cegos = float(df_conv_agg['Pontos_Cegos'].mean())

                        # Testes estatísticos (com guardas para N pequeno)
                        ic_95 = calcular_intervalo_confianca_95(dados_convergencia)
                        normalidade = testar_normalidade_shapiro(dados_convergencia)
                        cv = calcular_coeficiente_variacao(dados_convergencia)
                        outliers = detectar_outliers_iqr(dados_convergencia)
                        robustez = validar_robustez_amostral(n_amostras)

                        # ── SCORECARD PRINCIPAL ────────────────────────────────
                        st.markdown("### ✔️ Resumo da Convergência Temática")

                        col_cv1, col_cv2, col_cv3, col_cv4 = st.columns(4)

                        with col_cv1:
                            st.metric(
                                'Convergência Global (Média)',
                                f'{media_conv:.1f}%',
                                help="Sincronização considerando TODOS os temas (compartilhados + exclusivos). Temas exclusivos penalizam o índice.",
                            )
                            st.caption(f'DP: ±{dp_conv:.1f}% | Comuns: {media_alinhamento:.1f}%')

                        with col_cv2:
                            st.metric('Mediana (Centro)', f'{mediana_conv:.1f}%')
                            st.caption(f'Faixa 50% (Q1–Q3): {q1_conv:.1f}%–{q3_conv:.1f}%')

                        with col_cv3:
                            st.metric(
                                'Cobertura (Jaccard)',
                                f'{media_jaccard:.1f}%',
                                help="Percentual de temas em comum sobre o total de temas distintos falados por ambos.",
                            )
                            st.caption(f'Média: {media_compartilhados:.1f} temas/APA')

                        with col_cv4:
                            st.metric('Amplitude', f'{min_conv:.1f}% – {max_conv:.1f}%')
                            st.caption(
                                f'N = {n_amostras} analisadas'
                                + (f' ({n_excluidas} sem áudio/temas)' if n_excluidas > 0 else '')
                            )

                        # ── LEITURA DIRECIONAL (RISCO VS. CONSTRUTIVOS) ────────
                        st.markdown("#### 🧭 Leitura Direcional (Divergência Intencional vs. Escuta)")
                        col_tac1, col_tac2, col_tac3 = st.columns(3)

                        with col_tac1:
                            st.metric(
                                'Convergência Construtiva',
                                f'{media_construtiva:.1f}%',
                                help="Sincronização apenas nos temas de Proteção, Contexto e Progressão (exclui temas de Risco, onde não espelhar pode ser intencional).",
                            )
                            st.caption('Sem penalizar desvio em Risco')

                        with col_tac2:
                            st.metric(
                                'Redirecionamento Temático',
                                f'{taxa_redirecionamento:.0f}%' if taxa_redirecionamento is not None else 'N/D',
                                help="Percentual das APAs com fala de risco em que o negociador evitou espelhar o risco e conduziu para proteção/progressão.",
                            )
                            st.caption(
                                f'{n_redir} de {n_com_risco} APAs com risco'
                                if n_com_risco > 0
                                else 'Sem temas de risco detectados'
                            )

                        with col_tac3:
                            st.metric(
                                'Pontos Cegos (Média)',
                                f'{media_pontos_cegos:.1f}',
                                help="Média de temas de Contexto ou Proteção trazidos pelo causador que não foram abordados pelo negociador.",
                            )
                            st.caption('Temas construtivos ignorados/APA')

                        # ════════════════════════════════════════════
                        # 🔍 AUDITORIA ESTATÍSTICA
                        # ════════════════════════════════════════════

                        st.markdown("---")
                        st.markdown("### 🔍 Validação Estatística (Qualidade dos Dados)")

                        st.markdown(f"""
                        <div style='
                            background-color: rgba(255, 174, 66, 0.1);
                            border-left: 4px solid #FFB84D;
                            padding: 15px;
                            border-radius: 5px;
                            margin-bottom: 20px;
                        '>
                        <h5 style='color: #FFB84D; margin-top: 0;'>
                        ⚠️ {robustez['nivel']} — Nível de Confiabilidade
                        </h5>
                        <p style='color: #ddd; margin-bottom: 10px;'>
                        <strong>Status:</strong> {robustez['descricao']}<br>
                        <strong>Confiança nos resultados:</strong> {robustez['confianca']}<br>
                        <strong>Progresso:</strong> {min(100, robustez['percentual_recomendacao']):.0f}% do recomendado ({n_amostras}/30 APAs)
                        </p>
                        </div>
                        """, unsafe_allow_html=True)

                        col_audit1, col_audit2 = st.columns(2)

                        with col_audit1:
                            st.markdown("**📐 Distribuição dos Dados**")
                            ic_texto = (
                                f"[{ic_95['limite_inferior']:.1f}% – {ic_95['limite_superior']:.1f}%]"
                                if n_amostras >= 2
                                else "N/D (N < 2)"
                            )
                            cv_texto = (
                                f"{cv['valor']:.1f}% {cv['status'].split()[0]}"
                                if n_amostras >= 2
                                else cv['status']
                            )
                            df_audit_1 = pd.DataFrame({
                                'Métrica': [
                                    'IC 95% da Média',
                                    'Coeficiente de Variação',
                                    'Normalidade (Shapiro-Wilk)'
                                ],
                                'Valor': [ic_texto, cv_texto, normalidade['interpretacao']]
                            })
                            st.dataframe(df_audit_1, use_container_width=True, hide_index=True)

                        with col_audit2:
                            st.markdown("**🔎 Detecção de Anomalias**")
                            outlier_status = (
                                "ℹ️ Requer N ≥ 4 APAs"
                                if n_amostras < 4
                                else (
                                    "🟢 Nenhum outlier"
                                    if not outliers['tem_outliers']
                                    else f"🟡 {outliers['quantidade']} outlier(s) detectado(s)"
                                )
                            )
                            df_audit_2 = pd.DataFrame({
                                'Métrica': [
                                    'Outliers (Valores Anômalos)',
                                    'Amostra Analisada',
                                    'Variabilidade'
                                ],
                                'Valor': [
                                    outlier_status,
                                    f"{n_amostras} de {meta_conv['n_total_filtro']} APAs",
                                    cv['status']
                                ]
                            })
                            st.dataframe(df_audit_2, use_container_width=True, hide_index=True)

                        # ════════════════════════════════════════════
                        # 📚 EXPLICAÇÕES EM LINGUAGEM LEIGA
                        # ════════════════════════════════════════════

                        if normalidade['p_value'] is None:
                            p_value_interpretation = "ℹ️ Amostra menor que 3 APAs — teste não aplicável."
                        elif normalidade['eh_normal']:
                            p_value_interpretation = f"✅ p = {normalidade['p_value']:.4f} — Dados aproximadamente normais"
                        else:
                            p_value_interpretation = f"⚠️ p = {normalidade['p_value']:.4f} — Dados não seguem distribuição normal (prefira a Mediana e Q1–Q3)"

                        texto_meta_amostra = (
                            f"Colete mais **{robustez['deficit']:.0f} APAs** para atingir N = 30."
                            if robustez['deficit'] > 0
                            else f"✅ Meta amostral atingida (N = {n_amostras} ≥ 30 APAs)."
                        )

                        with st.expander("📚 O que significam esses números? (Guia rápido para leigos)", expanded=False):
                            st.markdown(f"""
**1️⃣ Convergência Global vs. Convergência Construtiva e Redirecionamento Temático**
- **Convergência Global ({media_conv:.1f}%):** mede o quanto negociador e causador falam dos **mesmos assuntos com a mesma intensidade**, descontando qualquer tema ignorado por um dos lados.
- **Convergência Construtiva ({media_construtiva:.1f}%):** mesma leitura, mas considerando **apenas os temas de Proteção, Contexto e Progressão** — ou seja, **sem penalizar** quando o negociador evita intencionalmente repetir temas de risco/letalidade.
- **Redirecionamento Temático ({f"{taxa_redirecionamento:.0f}%" if taxa_redirecionamento is not None else "N/D"}):** quando o causador traz um tema de risco (ex.: ideação suicida), mostra em quantas ocorrências o negociador **não espelhou** o risco e **puxou a conversa para proteção ou progressão**.
- **Pontos Cegos ({media_pontos_cegos:.1f} temas/APA):** temas de contexto ou proteção que o causador mencionou, mas que ficaram sem resposta do negociador.
- **Cobertura / Jaccard ({media_jaccard:.1f}%):** porcentagem de assuntos em comum sobre todos os assuntos levantados na ocorrência.

**2️⃣ Média ({media_conv:.1f}%) vs. Mediana ({mediana_conv:.1f}%) e Faixa Típica (Q1–Q3)**
- A **Média** é a soma dividida pelo total (sensível a valores muito altos ou muito baixos).
- A **Mediana** é o valor do meio: metade das APAs ficou abaixo dela e metade acima.
- A **Faixa Q1–Q3 ({q1_conv:.1f}% – {q3_conv:.1f}%)** mostra onde estão os **50% centrais** (a faixa mais comum das ocorrências).

**3️⃣ Intervalo de Confiança 95% da Média: [{ic_95['limite_inferior']:.1f}% – {ic_95['limite_superior']:.1f}%]**
- É a margem de segurança de onde está a **média verdadeira** (não onde caem as APAs individuais). Com **N = {n_amostras}** (seu caso atual), a margem é de **±{ic_95['margem_erro']:.1f}%**; quanto mais APAs coletadas, menor essa margem.

**4️⃣ Coeficiente de Variação (CV = {cv['valor']:.1f}%)**
- Mede se as ocorrências são parecidas entre si ou muito diferentes (`< 15%` consistente | `15%–30%` moderada | `> 30%` alta variação).

**5️⃣ Normalidade e Outliers**
- **Shapiro-Wilk:** {p_value_interpretation}
- **Outliers:** {'Nenhum valor fora da curva' if not outliers['tem_outliers'] else f"{outliers['quantidade']} ocorrência(s) muito diferente(s) da maioria"}

**6️⃣ Tamanho da Amostra (N = {n_amostras} → {robustez['nivel']})**
- {texto_meta_amostra}
                            """)

                        # ── DISTRIBUIÇÃO ─────────────────────────────
                        st.markdown("---")
                        st.markdown("### ✔️ Distribuição da Convergência")

                        col_cv_hist1, col_cv_hist2 = st.columns(2)

                        with col_cv_hist1:
                            fig_conv_hist = px.histogram(
                                df_conv_agg,
                                x='Convergencia',
                                nbins=8,
                                title='Distribuição da Convergência Global'
                            )
                            fig_conv_hist.update_traces(marker_color='#FF8C00')
                            fig_conv_hist.update_layout(
                                paper_bgcolor='rgba(0,0,0,0)',
                                plot_bgcolor='rgba(0,0,0,0)',
                                font_color='#FFF',
                                height=300,
                                xaxis_title='Convergência Global (%)',
                                yaxis_title='Número de Negociações'
                            )
                            st.plotly_chart(fig_conv_hist, use_container_width=True)

                        with col_cv_hist2:
                            fig_box_conv = px.box(
                                df_conv_agg,
                                y='Convergencia',
                                title='Faixa Típica de Convergência (Box Plot)'
                            )
                            fig_box_conv.update_traces(marker_color='#FF8C00')
                            fig_box_conv.update_layout(
                                paper_bgcolor='rgba(0,0,0,0)',
                                plot_bgcolor='rgba(0,0,0,0)',
                                font_color='#FFF',
                                height=300,
                                yaxis_title='Convergência Global (%)'
                            )
                            st.plotly_chart(fig_box_conv, use_container_width=True)

                        # ── GRÁFICO DE DISPERSÃO INDIVIDUAL ─────────────────
                        st.markdown("---")
                        st.markdown("### 📍 Dispersão Individual (Cada APA)")

                        df_scatter = df_conv_agg.copy()
                        df_scatter['Ordem'] = range(1, len(df_scatter) + 1)
                        # Garante tamanho visível mínimo mesmo quando Compartilhados == 0
                        df_scatter['Tamanho_Bolha'] = df_scatter['Compartilhados'].clip(lower=1)

                        fig_scatter = px.scatter(
                            df_scatter,
                            x='Ordem',
                            y='Convergencia',
                            title='Convergência Global por Negociação',
                            labels={'Ordem': 'Sequência das APAs analisadas', 'Convergencia': 'Convergência Global (%)'},
                            size='Tamanho_Bolha',
                            size_max=24,
                            hover_data={
                                'APA': True,
                                'Convergencia': ':.1f',
                                'Cobertura_Jaccard': ':.1f',
                                'Compartilhados': True,
                                'Tamanho_Bolha': False,
                                'Ordem': False,
                            }
                        )

                        fig_scatter.add_hrect(
                            y0=q1_conv,
                            y1=q3_conv,
                            fillcolor="gray",
                            opacity=0.2,
                            layer="below",
                            annotation_text="Faixa Típica (50% centrais: Q1–Q3)",
                            annotation_position="top left"
                        )

                        fig_scatter.add_hline(
                            y=media_conv,
                            line_dash="dash",
                            line_color="#FF4B4B",
                            annotation_text=f"Média: {media_conv:.1f}%",
                            annotation_position="right"
                        )

                        fig_scatter.add_hline(
                            y=mediana_conv,
                            line_dash="dot",
                            line_color="#10b981",
                            annotation_text=f"Mediana: {mediana_conv:.1f}%",
                            annotation_position="bottom right"
                        )

                        fig_scatter.update_traces(marker_color='#FF8C00')
                        fig_scatter.update_layout(
                            paper_bgcolor='rgba(0,0,0,0)',
                            plot_bgcolor='rgba(0,0,0,0)',
                            font_color='#FFF',
                            height=420,
                            xaxis_title='Ocorrências analisadas (passe o mouse para ver o ID)',
                            yaxis_title='Convergência Global (%)',
                            hovermode='closest'
                        )

                        st.plotly_chart(fig_scatter, use_container_width=True)

                        with st.expander("📘 Como ler os gráficos e entender os resultados (guia para leigos)", expanded=False):
                            st.markdown(f"""
**1. O que este painel descreve?**  
Ele compara os temas identificados nas falas do **causador** e do **negociador principal** para observar padrões de comportamento:
- **Convergência Global ({media_conv:.1f}%):** proporção de temas em comum ponderada pelo alinhamento de frequência entre os dois lados.
- **Convergência Construtiva ({media_construtiva:.1f}%):** mesma leitura, mas considerando apenas temas de **Proteção, Contexto e Progressão** (sem contar temas de Risco).
- **Redirecionamento Temático ({f"{taxa_redirecionamento:.0f}%" if taxa_redirecionamento is not None else "N/D"}):** frequência com que, diante de falas de risco do causador, o negociador não repetiu o tema de risco e abordou temas de proteção ou progressão.
- **Pontos Cegos ({media_pontos_cegos:.1f} temas/APA):** média de temas de contexto/proteção falados pelo causador que não apareceram na fala do negociador.

**2. Como ler o Gráfico de Dispersão (cada bolinha = 1 APA):**
- **Altura da bolinha (eixo vertical):** indica a Convergência Global observada naquela ocorrência.
- **Tamanho da bolinha:** bolinhas **maiores** indicam mais temas compartilhados; bolinhas **menores** indicam menos temas em comum.
- **Faixa cinza (Q1–Q3 = {q1_conv:.1f}% a {q3_conv:.1f}%):** concentra os **50% centrais** das ocorrências analisadas (comportamento típico da amostra).
  - Bolinha **acima da faixa cinza** = maior sobreposição temática que a maioria da amostra.
  - Bolinha **dentro da faixa cinza** = dentro do padrão central observado.
  - Bolinha **abaixo da faixa cinza** = menor sobreposição temática que a maioria da amostra (pode indicar divergência intencional ou foco distinto).
- **Linha vermelha tracejada ({media_conv:.1f}%):** Média da amostra.
- **Linha verde pontilhada ({mediana_conv:.1f}%):** Mediana (metade das ocorrências fica acima e metade abaixo).

**3. Como ler o Histograma e o Box Plot (gráficos de distribuição):**
- **Histograma (esquerda):** mostra quantas ocorrências ficaram em cada faixa de porcentagem.
- **Box Plot (direita):** a caixa laranja resume os 50% centrais dos dados; a linha dentro da caixa é a mediana; pontos isolados fora das hastes são valores extremos (*outliers*).
                            """)

                        # ── ANÁLISE POR NEGOCIADOR (SE FILTRADO) ──────
                        if filtro_neg_g != "Todos":
                            st.markdown("---")
                            st.markdown("#### ✔️ Perfil Descritivo do Negociador")

                            txt_redir_neg = (
                                f"{taxa_redirecionamento:.0f}% ({n_redir}/{n_com_risco} APAs com risco)"
                                if taxa_redirecionamento is not None
                                else "N/D (sem falas de risco detectadas)"
                            )
                            st.markdown(f"""
                            - **Negociador:** {filtro_neg_g} *(N = {n_amostras} APAs analisadas)*
                            - **Convergência Global:** Média {media_conv:.1f}% | Mediana {mediana_conv:.1f}% (Q1–Q3: {q1_conv:.1f}%–{q3_conv:.1f}%)
                            - **Convergência Construtiva (sem Risco):** Média {media_construtiva:.1f}%
                            - **Redirecionamento Temático em Risco:** {txt_redir_neg}
                            - **Pontos Cegos (Média):** {media_pontos_cegos:.1f} temas de contexto/proteção não respondidos por APA
                            """)

                        # ── LEITURA DESCRITIVA ───────────────────────
                        st.markdown("---")
                        st.markdown("### ✔️ Síntese Descritiva Observada")

                        txt_redir_geral = (
                            f"**{n_redir} de {n_com_risco} ({taxa_redirecionamento:.1f}%)**"
                            if taxa_redirecionamento is not None
                            else "N/D"
                        )
                        st.markdown(f"""
                        **O que os registros mostram ({n_amostras} APAs analisadas de {meta_conv['n_total_filtro']} filtradas):**

                        - **Convergência Global:** Média **{media_conv:.1f}%** (DP ±{dp_conv:.1f}%) | Mediana **{mediana_conv:.1f}%** (Q1–Q3: {q1_conv:.1f}%–{q3_conv:.1f}%)
                        - **Convergência Construtiva (sem Risco):** Média **{media_construtiva:.1f}%**
                        - **Cobertura de Temas (Jaccard):** Média **{media_jaccard:.1f}%** (~{media_compartilhados:.1f} temas compartilhados/APA)
                        - **Redirecionamento Temático diante de Risco:** observado em {txt_redir_geral} das ocorrências com fala de risco
                        - **Pontos Cegos (Contexto/Proteção não respondidos):** média de **{media_pontos_cegos:.1f}** temas/APA

                        ---

                        **🔍 Limites Metodológicos (Leitura Científica):**
                        - Esta análise é **descritiva e exploratória** sobre o vocabulário das transcrições (`DICIONARIO_OPERACIONAL`).
                        - Os índices **não constituem escala psicométrica validada** e **não inferem causalidade** nem qualidade clínica isolada.
                        - Baixa sobreposição temática em ocorrências com fala de risco pode refletir **estratégia intencional de não reforçar o discurso letal**; recomenda-se sempre cruzar os números com a leitura qualitativa da ocorrência.
                        - **Amostra atual:** `N = {n_amostras}` APAs ({robustez['nivel']} — {robustez['confianca']}).
                        """)

                    else:
                        st.info('⚠️ Sem dados suficientes para calcular convergência temática nos filtros atuais.')

                except Exception as e:
                    st.warning(f'⚠️ Erro ao processar convergência: {str(e)[:80]}')
            else:
                st.warning('⚠️ Colunas de transcrição não encontradas.')
    # ──────────────────────────────────────────────────────────
    # ANÁLISE: REGRESSÃO LINEAR MULTIVARIADA
    # O que prediz queda de agressividade? Análise robusta e validada
    # ──────────────────────────────────────────────────────────

    st.markdown("""
    <div class='info-card'>
    <h5 style='color: #FFD700; margin-top: 0;'>O que Prediz Queda de Agressividade?</h5>
    <p style='font-size:1.1rem;color:#ddd;'>
    Análise multivariada com validação estatística.
    Identifica quais fatores realmente influenciam a redução de agressividade,
    controlando confundidores (viés de negociador, tipo de ocorrência, etc).
    </p>
    </div>
    """, unsafe_allow_html=True)

    # ──────────────────────────────────────────────────────────
    # BOTÃO TOGGLE
    # ──────────────────────────────────────────────────────────
    col_left, col_center, col_right = st.columns([1, 1, 1])
    with col_center:
        is_regressao = render_toggle_button(
            label="✔️ Abrir Análise Multivariada",
            session_key="analise_regressao",
            button_key="btn_analise_regressao"
        )

    st.markdown("---")

    # ──────────────────────────────────────────────────────────
    # CONTEÚDO (Dentro do if)
    # ──────────────────────────────────────────────────────────
    if is_regressao:
        
        # ═══════════════════════════════════════════════════════════
        # PASSO 1: PREPARAR DADOS
        # ═══════════════════════════════════════════════════════════
        
        with st.spinner("⏳ Preparando dados..."):
            # Encontrar colunas
            
            col_agr_princ_ch = analise.achar_coluna(df_quali_filt, "Principal", "Agressividade", "Chegada")
            col_agr_princ_en = analise.achar_coluna(df_quali_filt, "Principal", "Agressividade", "Encerramento")
            col_agr_sec_ch = analise.achar_coluna(df_quali_filt, "Secundário", "Agressividade", "Chegada")
            col_agr_sec_en = analise.achar_coluna(df_quali_filt, "Secundário", "Agressividade", "Encerramento")
            col_agr_lider_ch = analise.achar_coluna(df_quali_filt, "Líder", "Agressividade", "Chegada")
            col_agr_lider_en = analise.achar_coluna(df_quali_filt, "Líder", "Agressividade", "Encerramento")

            col_recep_princ_ch = analise.achar_coluna(df_quali_filt, "Principal", "Receptividade", "Chegada")
            
            # Validar colunas
            colunas_necessarias = [col_agr_princ_ch, col_agr_princ_en, col_agr_sec_ch, 
                                col_agr_sec_en, col_agr_lider_ch, col_agr_lider_en]
            
            if not all(colunas_necessarias):
                st.error("❌ Colunas de agressividade não encontradas. Verifique o formulário.")
            else:
                # Calcular deltas
                df_reg_prep = analise.calcular_delta_agressividade_consenso(
                    df_quali_filt,
                    col_agr_princ_ch, col_agr_princ_en,
                    col_agr_sec_ch, col_agr_sec_en,
                    col_agr_lider_ch, col_agr_lider_en
                )
                
                # Preparar para regressão
                df_modelo, erro = analise.preparar_dados_regressao(
                    df_reg_prep,
                    col_tempo="Tempo de Negociação Real",
                    col_negociador="Negociador Principal do incidente crítico",
                    col_tipologia="Tipologia",
                    col_modalidade="Modalidade",
                    col_resolucao="Resolução",
                    col_recep_chegada=col_recep_princ_ch
                )
                
                if erro:
                    st.warning(f"⚠️ {erro}")
                else:
                    # ═══════════════════════════════════════════════════════════
                    # PASSO 2: AJUSTAR MODELO
                    # ═══════════════════════════════════════════════════════════
                    
                    resultado_modelo, erro_modelo = analise.ajustar_regressao_linear(df_modelo)
                    
                    if erro_modelo:
                        st.error(f"❌ {erro_modelo}")
                    else:
                        
                        # ═══════════════════════════════════════════════════════════
                        # SEÇÃO 1: RESUMO DO MODELO
                        # ═══════════════════════════════════════════════════════════
                        
                        st.markdown("""
                        <div class='info-card'>
                        <h5 style='color: #FFD700;'>Qualidade do Modelo</h5>
                        """, unsafe_allow_html=True)
                        
                        col1, col2, col3, col4 = st.columns(4)
                        
                        with col1:
                            st.metric("N (Ocorrências)", resultado_modelo['n'])
                        with col2:
                            st.metric("R² (Variância Explicada)", f"{resultado_modelo['r2']:.1%}")
                        with col3:
                            st.metric("R² Ajustado", f"{resultado_modelo['r2_adj']:.1%}")
                        with col4:
                            p_f = resultado_modelo['p_f']
                            sig = "✅ Significativo" if p_f < 0.05 else "❌ Não significativo"
                            st.metric("Modelo Global", sig)
                        
                        st.markdown("""
                        <div style='background: rgba(255,255,255,0.05); padding: 10px; border-radius: 8px; margin-top: 10px;'>
                        <strong>Interpretação:</strong> O modelo explica <strong>{:.1%}</strong> da variação em queda de agressividade.
                        O p-value global é <strong>{:.4f}</strong> ({}).
                        </div>
                        """.format(
                            resultado_modelo['r2'],
                            resultado_modelo['p_f'],
                            "✅ Modelo válido (p < 0.05)" if resultado_modelo['p_f'] < 0.05 else "❌ Modelo fraco (p ≥ 0.05)"
                        ), unsafe_allow_html=True)
                        
                        st.markdown("</div>", unsafe_allow_html=True)
                        
                        # ═══════════════════════════════════════════════════════════
                        # SEÇÃO 2: COEFICIENTES
                        # ═══════════════════════════════════════════════════════════
                        
                        st.markdown("""
                        <div class='info-card'>
                        <h5 style='color: #FFD700;'>🎯 Coeficientes do Modelo</h5>
                        """, unsafe_allow_html=True)
                        
                        df_coef = analise.extrair_coeficientes_significativos(resultado_modelo)
                        
                        # Tabela formatada
                        st.dataframe(
                            df_coef.style.format({
                                'Coeficiente': '{:.3f}',
                                'SE': '{:.3f}',
                                't-stat': '{:.2f}',
                                'p-value': '{:.4f}',
                                'IC_Lower': '{:.3f}',
                                'IC_Upper': '{:.3f}'
                            }).highlight_max(subset=['Coeficiente'], color='#10b981', axis=0)
                            .highlight_min(subset=['Coeficiente'], color='#f59e0b', axis=0),
                            use_container_width=True,
                            hide_index=True
                        )
                        
                        # Gráfico de coeficientes com IC
                        df_plot = df_coef[df_coef['Variável'] != '(Intercept)'].copy()
                        
                        fig = go.Figure()
                        fig.add_trace(go.Scatter(
                            x=df_plot['IC_Lower'],
                            y=df_plot['Variável'],
                            mode='markers',
                            marker=dict(size=1, color='rgba(0,0,0,0)'),
                            showlegend=False
                        ))
                        
                        fig.add_trace(go.Scatter(
                            x=df_plot['Coeficiente'],
                            y=df_plot['Variável'],
                            mode='markers',
                            marker=dict(
                                size=8,
                                color=['#10b981' if x > 0 else '#f59e0b' for x in df_plot['Coeficiente']]
                            ),
                            name='Coeficiente',
                            text=df_plot.apply(
                                lambda r: f"{r['Variável']}<br>β = {r['Coeficiente']:.3f}<br>p = {r['p-value']:.4f}",
                                axis=1
                            ),
                            hovertemplate='%{text}<extra></extra>'
                        ))
                        
                        for idx, row in df_plot.iterrows():
                            fig.add_trace(go.Scatter(
                                x=[row['IC_Lower'], row['IC_Upper']],
                                y=[row['Variável'], row['Variável']],
                                mode='lines',
                                line=dict(color='#888', width=2),
                                showlegend=False,
                                hoverinfo='skip'
                            ))
                        
                        fig.add_vline(x=0, line_dash="dash", line_color="gray", opacity=0.5)
                        fig.update_layout(
                            title="Coeficientes com IC 95%",
                            xaxis_title="Coeficiente",
                            yaxis_title="Variável",
                            height=400,
                            paper_bgcolor="rgba(0,0,0,0)",
                            plot_bgcolor="rgba(0,0,0,0)",
                            font_color="#FFF",
                            hovermode='closest'
                        )
                        st.plotly_chart(fig, use_container_width=True)
                        
                        st.markdown("</div>", unsafe_allow_html=True)
                        
                        # ═══════════════════════════════════════════════════════════
                        # SEÇÃO 3: COMPARAÇÃO DE PERCEPÇÕES
                        # ═══════════════════════════════════════════════════════════
                        
                        st.markdown("""
                        <div class='info-card'>
                        <h5 style='color: #FFD700;'>Triangulação: Consenso dos 3 Negociadores</h5>
                        """, unsafe_allow_html=True)
                        
                        col_tri1, col_tri2, col_tri3, col_tri4 = st.columns(4)
                        
                        delta_princ_mean = df_reg_prep['delta_princ'].dropna().mean()
                        delta_sec_mean = df_reg_prep['delta_sec'].dropna().mean()
                        delta_lider_mean = df_reg_prep['delta_lider'].dropna().mean()
                        delta_cons_mean = df_reg_prep['delta_consenso'].dropna().mean()
                        
                        with col_tri1:
                            st.metric("Principal (Média)", f"{delta_princ_mean:.2f}")
                        with col_tri2:
                            st.metric("Secundário (Média)", f"{delta_sec_mean:.2f}")
                        with col_tri3:
                            st.metric("Líder (Média)", f"{delta_lider_mean:.2f}")
                        with col_tri4:
                            st.metric("Consenso (Média)", f"{delta_cons_mean:.2f}")
                        
                        # Gráfico de distribuição
                        fig_dist = go.Figure()
                        
                        for label, dados, cor in [
                            ("Principal", df_reg_prep['delta_princ'].dropna(), '#F97316'),
                            ("Secundário", df_reg_prep['delta_sec'].dropna(), '#FB923C'),
                            ("Líder", df_reg_prep['delta_lider'].dropna(), '#FBBF24'),
                            ("Consenso", df_reg_prep['delta_consenso'].dropna(), '#10b981')
                        ]:
                            fig_dist.add_trace(go.Box(y=dados, name=label, marker_color=cor))
                        
                        fig_dist.update_layout(
                            title="Distribuição de Deltas por Negociador",
                            yaxis_title="Delta de Agressividade",
                            height=350,
                            paper_bgcolor="rgba(0,0,0,0)",
                            plot_bgcolor="rgba(0,0,0,0)",
                            font_color="#FFF",
                            boxmode='group'
                        )
                        st.plotly_chart(fig_dist, use_container_width=True)
                        
                        st.markdown("</div>", unsafe_allow_html=True)
                        
                        # ═══════════════════════════════════════════════════════════
                        # SEÇÃO 4: DIAGNÓSTICOS
                        # ═══════════════════════════════════════════════════════════
                        
                        st.markdown("""
                        <div class='info-card'>
                        <h5 style='color: #FFD700;'>Diagnósticos do Modelo</h5>
                        <p style='font-size: 0.85rem; color: #aaa;'>
                        Validação de assumções estatísticas.
                        </p>
                        """, unsafe_allow_html=True)
                        
                        diags = analise.diagnosticos_qualidade(resultado_modelo)
                        
                        col_d1, col_d2, col_d3 = st.columns(3)
                        
                        with col_d1:
                            status = "✅" if diags['normalidade']['p_value'] > 0.05 else "⚠️"
                            st.markdown(f"""
                            **{status} Normalidade dos Resíduos**
                            
                            p-value: {diags['normalidade']['p_value']:.4f}
                            
                            {diags['normalidade']['interpretacao']}
                            
                            _{diags['normalidade']['implicacao']}_
                            """)
                        
                        with col_d2:
                            status = "✅" if diags['homocedasticidade']['p_value'] > 0.05 else "⚠️"
                            st.markdown(f"""
                            **{status} Homocedasticidade**
                            
                            p-value: {diags['homocedasticidade']['p_value']:.4f}
                            
                            {diags['homocedasticidade']['interpretacao']}
                            
                            _{diags['homocedasticidade']['implicacao']}_
                            """)
                        
                        with col_d3:
                            vif_max = diags['colinearidade']['vif_max']
                            status = "✅" if vif_max < 5 else "⚠️"
                            st.markdown(f"""
                            **{status} Colinearidade (VIF)**
                            
                            VIF máximo: {vif_max:.2f}
                            
                            {diags['colinearidade']['interpretacao']}
                            
                            _{diags['colinearidade']['implicacao']}_
                            """)
                        
                        st.markdown("</div>", unsafe_allow_html=True)
                        
                        # ═══════════════════════════════════════════════════════════
                        # SEÇÃO 5: RESÍDUOS
                        # ═══════════════════════════════════════════════════════════
                        
                        st.markdown("""
                        <div class='info-card'>
                        <h5 style='color: #FFD700;'>Diagnóstico de Resíduos</h5>
                        """, unsafe_allow_html=True)
                        
                        col_res1, col_res2 = st.columns(2)
                        
                        with col_res1:
                            fig_res = go.Figure()
                            fig_res.add_trace(go.Scatter(
                                x=resultado_modelo['y_pred'],
                                y=resultado_modelo['residuos'],
                                mode='markers',
                                marker=dict(color='#F97316', size=6),
                                text=resultado_modelo['residuos'],
                                hovertemplate='Predito: %{x:.2f}<br>Resíduo: %{y:.2f}<extra></extra>'
                            ))
                            fig_res.add_hline(y=0, line_dash="dash", line_color="gray")
                            fig_res.update_layout(
                                title="Resíduos vs Preditos",
                                xaxis_title="Valores Preditos",
                                yaxis_title="Resíduos",
                                height=300,
                                paper_bgcolor="rgba(0,0,0,0)",
                                plot_bgcolor="rgba(0,0,0,0)",
                                font_color="#FFF"
                            )
                            st.plotly_chart(fig_res, use_container_width=True)
                        
                        with col_res2:
                            fig_qq = go.Figure()
                            res_sorted = np.sort(resultado_modelo['residuos'])
                            q_teorico = np.sort(np.random.normal(0, resultado_modelo['se_residuos'], 1000))
                            
                            fig_qq.add_trace(go.Scatter(
                                x=q_teorico,
                                y=res_sorted,
                                mode='markers',
                                marker=dict(color='#10b981', size=5),
                                name='Q-Q Plot'
                            ))
                            
                            # Linha diagonal
                            min_val = min(q_teorico.min(), res_sorted.min())
                            max_val = max(q_teorico.max(), res_sorted.max())
                            fig_qq.add_trace(go.Scatter(
                                x=[min_val, max_val],
                                y=[min_val, max_val],
                                mode='lines',
                                line=dict(color='gray', dash='dash'),
                                name='Normal',
                                showlegend=True
                            ))
                            
                            fig_qq.update_layout(
                                title="Q-Q Plot (Normalidade)",
                                xaxis_title="Quantis Teóricos",
                                yaxis_title="Quantis Observados",
                                height=300,
                                paper_bgcolor="rgba(0,0,0,0)",
                                plot_bgcolor="rgba(0,0,0,0)",
                                font_color="#FFF"
                            )
                            st.plotly_chart(fig_qq, use_container_width=True)
                        
                        st.markdown("</div>", unsafe_allow_html=True)

    st.markdown("---")

                                        

    # ============================================================
    # ANÁLISE DE PERFIL DE NEGOCIADORES
    # (Adicionar na Série Histórica, ANTES da "Síntese Interpretativa por IA")
    # ============================================================

    st.markdown("""
    <div class='info-card'>
    <h5 style='color: #FFD700;'>Perfil de Negociadores: Escuta Ativa vs Persuasão</h5>
    <p style='font-size:1.1rem;color:#ddd;'>
    Análise estatística comparativa dos padrões de negociação por negociador.
    Identifica tendências, agrupa similares e testa significância estatística.
    </p>
    </div>
    """, unsafe_allow_html=True)

    col_left, col_center, col_right = st.columns([1, 1, 1])

    with col_center:
        is_perfil_negociadores = render_toggle_button(
            label="✔️ Abrir Análise de Perfil",
            session_key="perfil_negociadores",
            button_key="btn_perfil_negociadores"
        )

    st.markdown("---")

    if is_perfil_negociadores:
        
        # ── CARREGAR DADOS ──────────────────────────────────────────
        try:
            # Importar função de análise
            from analise import (
                analisar_perfil_negociadores,
                gerar_grafo_palavras_com_estilo,
                gerar_legenda_negociadores_dinamica,
                gerar_tabela_score,
                gerar_scatter_score_efetividade,
                gerar_barras_grupos,
                classificar_tecnica
            )
            
            # Assumindo que df_tec está carregado (como nas análises anteriores)
            df_tec = st.session_state.get("df_tec", pd.DataFrame())
            
            if df_tec.empty:
                st.warning("⚠️ Tabela de técnicas não carregada.")
            else:
                
                # ── EXECUTAR ANÁLISE ────────────────────────────────────
                with st.spinner("⏳ Analisando perfis de negociadores..."):
                    resultado_analise = analisar_perfil_negociadores(df_tec)
                    
                    df_resultado = resultado_analise['df_resultado']
                    df_tec_classificado = resultado_analise['df_tecnicas_classificadas']
                    anova = resultado_analise['anova']
                    chi2 = resultado_analise['chi2']
                    kmeans = resultado_analise['kmeans']
                
                # Gerar paleta de cores para negociadores (dinâmica)
                negociadores_unicos = df_resultado['Negociador'].unique()
                paleta_cores = {
                    'laranja_forte': '#F97316',        # Laranja vibrante (principal)
                    'laranja_medio': '#FB923C',        # Laranja médio
                    'laranja_claro': '#FDBA74',        # Laranja claro
                    'laranja_muito_claro': '#FED7AA',  # Laranja pastel
                    'amarelo': '#FBBF24',              # Amarelo ouro
                    'amarelo_claro': '#FCD34D',        # Amarelo claro
                    'amber': '#F59E0B',                # Âmbar quente
                    'amber_claro': '#FDBF28',          # Âmbar claro
                    'preto': '#000000',                # Preto puro
                    'cinza_escuro': '#1F2937',         # Cinza escuro (neutro)
                    'cinza_medio': '#374151',          # Cinza médio
                    'laranja_escuro': '#EA580C',       # Laranja escuro
                    'vermelho_laranja': '#DC2626',     # Vermelho-laranja
                }
                
                # Converter para lista para melhor controle de alocação
                cores_lista = list(paleta_cores.values())
                
                # Alocar cores dinamicamente aos negociadores
                negociadores_cores = {
                    neg: cores_lista[i % len(cores_lista)]
                    for i, neg in enumerate(negociadores_unicos)
                }

                
                cores_lista = list(paleta_cores.values())
                negociadores_cores = {
                    neg: cores_lista[i % len(cores_lista)]
                    for i, neg in enumerate(negociadores_unicos)
                }
                
                # ── CRIAR TABS ──────────────────────────────────────────
                tab_score, tab_grafo, tab_stats, tab_kmeans = st.tabs([
                    "✔️ Scores e Efetividades",
                    "🕸️ Grafo de Palavras",
                    "✔️ Testes Estatísticos",
                    "✔️ Clusters (K-means)"
                ])
                
                # ── TAB 1: SCORES ───────────────────────────────────────
                with tab_score:
                    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>Score de Tendência</h5>
                    <p style='font-size:0.9rem;color:#aaa;'>
                    Score = -100 (100% Persuasão) a +100 (100% Escuta Ativa)
                    <br>Ponderado pela atitude do causador em cada técnica aplicada.
                    </p>
                    </div>
                    """, unsafe_allow_html=True)
                    
                    # Tabela
                    st.markdown("### Tabela de Resultados")
                    df_display = gerar_tabela_score(df_resultado)
                    st.dataframe(df_display, use_container_width=True, hide_index=True)
                    
                    # Gráfico Scatter
                    st.markdown("---")
                    st.markdown("### Score vs Efetividade Média")
                    fig_scatter = gerar_scatter_score_efetividade(df_resultado)
                    st.plotly_chart(fig_scatter, use_container_width=True)
                    
                    # Gráfico Barras
                    st.markdown("---")
                    st.markdown("### Distribuição de Técnicas")
                    fig_barras = gerar_barras_grupos(df_resultado)
                    st.plotly_chart(fig_barras, use_container_width=True)
                
                # ── TAB 2: GRAFO ────────────────────────────────────────
                
                #

                with tab_grafo:
                    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>🕸️ Rede de Palavras</h5>
                    <p style='font-size:0.9rem;color:#aaa;'>
                    Palavras dos trechos de transcrição, coloridas por negociador.
                    Tamanho = Frequência | Conexões = Co-ocorrência
                    </p>
                    </div>
                    """, unsafe_allow_html=True)
                    
                    # ── LEGENDA DINÂMICA ──
                    
                    if negociadores_cores:
                        st.markdown("""
                        <div style='
                            background: rgba(30, 30, 30, 0.85);
                            backdrop-filter: blur(16px) saturate(180%);
                            -webkit-backdrop-filter: blur(16px) saturate(180%);
                            border: 1px solid rgba(255, 255, 255, 0.1);
                            border-radius: 12px;
                            padding: 15px;
                            margin-bottom: 20px;
                        '>
                        <h5 style='color: #FFD700; margin-top: 0; margin-bottom: 15px;'>🎨 Legenda de Negociadores</h5>
                        <div style='display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px;'>
                        """, unsafe_allow_html=True)
                        
                        cols = st.columns(min(3, len(negociadores_cores)))
                        for i, (neg, cor) in enumerate(sorted(negociadores_cores.items())):
                            with cols[i % len(cols)]:
                                st.markdown(f"""
                                <div style='
                                    display: flex;
                                    align-items: center;
                                    background: rgba(255, 255, 255, 0.05);
                                    padding: 10px;
                                    border-radius: 8px;
                                    border-left: 4px solid {cor};
                                '>
                                    <div style='
                                        width: 24px;
                                        height: 24px;
                                        background-color: {cor};
                                        border-radius: 50%;
                                        margin-right: 10px;
                                    '></div>
                                    <span style='color: #FFF; font-weight: 500;'>{neg}</span>
                                </div>
                                """, unsafe_allow_html=True)
                        
                        st.markdown("</div></div>", unsafe_allow_html=True)
                    
                    with st.spinner("✔️ Gerando grafo com glassmorphism..."):
                        try:
                            net = gerar_grafo_palavras_com_estilo(df_tec_classificado, negociadores_cores)
                            
                            if net is None:
                                st.warning("⚠️ Dados insuficientes para gerar o grafo (precisa de mais trechos de transcrição).")
                            else:
                                try:
                                    import tempfile
                                    import os
                                    
                                    # Usar arquivo temporário
                                    with tempfile.NamedTemporaryFile(mode='w', suffix='.html', delete=False) as f:
                                        temp_file = f.name
                                    
                                    # Renderizar e salvar
                                    net.write_html(temp_file, notebook=False)
                
                                    # Ler arquivo
                                    with open(temp_file, 'r', encoding='utf-8') as f:
                                        html_content = f.read()
                                    
                                    # INJETAR CSS PARA FUNDO PRETO/GLASSMORPHISM
                                    html_content = html_content.replace(
                                        '<style type="text/css">',
                                        '''<style type="text/css">
                                        html, body {
                                            margin: 0;
                                            padding: 0;
                                            background: rgba(0, 0, 0, 0.95) !important;
                                            backdrop-filter: blur(16px) saturate(180%);
                                            -webkit-backdrop-filter: blur(16px) saturate(180%);
                                        }
                                        #mynetwork {
                                            background: rgba(30, 30, 30, 0.9) !important;
                                            backdrop-filter: blur(16px) saturate(180%);
                                            -webkit-backdrop-filter: blur(16px) saturate(180%);
                                        }
                                        '''
                                    )
                                    
                                    # Exibir grafo
                                    st.components.v1.html(html_content, height=800, scrolling=True)
                                    
                                    # Limpar arquivo temporário
                                    try:
                                        os.remove(temp_file)
                                    except:
                                        pass
                                    
                                    st.success("✅ Grafo gerado com sucesso!")
                                    
                                    # Informações sobre o grafo
                                    st.markdown("""
                                    ### 💡 Como interpretar:
                                    - **Bolinha GRANDE**: Palavra muito frequente
                                    - **Bolinha PEQUENA**: Palavra pouco frequente
                                    - **COR**: Qual negociador mais usou a palavra
                                    - **LINHAS**: Palavras que aparecem juntas nos trechos
                                    """)
                                    
                                except Exception as e:
                                    st.error(f"❌ Erro ao renderizar grafo: {str(e)[:80]}")
                        
                        except Exception as e:
                            st.error(f"❌ Erro geral: {str(e)[:100]}")
                
                # ── TAB 3: TESTES ESTATÍSTICOS ──────────────────────────
                with tab_stats:
                    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>Testes Estatísticos</h5>
                    <p style='font-size:0.9rem;color:#aaa;'>
                    Validação estatística das diferenças entre negociadores.
                    </p>
                    </div>
                    """, unsafe_allow_html=True)
                    
                    # ANOVA
                    if anova:
                        st.markdown("### 🧪 ANOVA - Efetividade entre Negociadores")
                        
                        col1, col2, col3 = st.columns(3)
                        with col1:
                            st.metric("F-statistic", anova['f_statistic'])
                        with col2:
                            st.metric("P-value", anova['p_value'])
                        with col3:
                            status = "✅ Significativo" if anova['significativo'] else "❌ Não significativo"
                            st.metric("Resultado", status)
                        
                        st.markdown(f"**Interpretação:** {anova['interpretacao']}")
                        st.markdown("---")
                    
                    # Chi-quadrado
                    if chi2:
                        st.markdown("### 🧪 Chi-Quadrado - Distribuição de Técnicas")
                        
                        col1, col2, col3, col4 = st.columns(4)
                        with col1:
                            st.metric("χ²-statistic", chi2['chi2_statistic'])
                        with col2:
                            st.metric("P-value", chi2['p_value'])
                        with col3:
                            st.metric("Graus de Liberdade", chi2['df'])
                        with col4:
                            status = "✅ Significativo" if chi2['significativo'] else "❌ Não significativo"
                            st.metric("Resultado", status)
                        
                        st.markdown(f"**Interpretação:** {chi2['interpretacao']}")
                
                # ── TAB 4: K-MEANS ──────────────────────────────────────
                with tab_kmeans:
                    st.markdown("""
                    <div class='info-card'>
                    <h5 style='color: #FFD700; margin-top: 0;'>Clustering K-means (k=2)</h5>
                    <p style='font-size:0.9rem;color:#aaa;'>
                    Agrupa negociadores em 2 clusters: Escuta Ativa vs Persuasão/Influência.
                    </p>
                    </div>
                    """, unsafe_allow_html=True)
                    
                    # Tabela com clusters
                    st.markdown("### ✔️ Atribuição de Clusters")
                    df_clusters = df_resultado[['Negociador', 'Score Tendência', 'Cluster']].copy()
                    
                    if 'Perfil_Cluster' in df_resultado.columns:
                        df_clusters['Perfil'] = df_resultado['Perfil_Cluster']
                    
                    st.dataframe(df_clusters, use_container_width=True, hide_index=True)
                    
                    # Visualizar clusters
                    st.markdown("---")
                    st.markdown("### ✔️ Visualização dos Clusters")
                    
                    fig_clusters = go.Figure()
                    
                    for cluster in sorted(df_resultado['Cluster'].unique()):
                        df_cluster = df_resultado[df_resultado['Cluster'] == cluster]
                        
                        perfil = df_cluster['Perfil_Cluster'].iloc[0] if 'Perfil_Cluster' in df_resultado.columns else f"Cluster {cluster}"
                        cor = '#10b981' if perfil == 'Escuta Ativa' else '#f59e0b'
                        
                        fig_clusters.add_trace(go.Scatter(
                            x=df_cluster['Score Tendência'],
                            y=df_cluster['Efetividade Escuta'],
                            mode='markers+text',
                            name=perfil,
                            text=df_cluster['Negociador'],
                            textposition='top center',
                            marker=dict(size=15, color=cor),
                        ))
                    
                    fig_clusters.update_layout(
                        title='Clustering de Negociadores',
                        xaxis_title='Score Tendência',
                        yaxis_title='Efetividade Escuta Ativa',
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        font_color="#FFF",
                        height=500
                    )
                    
                    st.plotly_chart(fig_clusters, use_container_width=True)
                    
                    # Interpretação
                    st.markdown("---")
                    st.markdown("### 💡 Interpretação")
                    
                    for cluster in sorted(df_resultado['Cluster'].unique()):
                        df_clust = df_resultado[df_resultado['Cluster'] == cluster]
                        
                        perfil = df_clust['Perfil_Cluster'].iloc[0] if 'Perfil_Cluster' in df_resultado.columns else f"Cluster {cluster}"
                        negociadores = ', '.join(df_clust['Negociador'].tolist())
                        score_medio = df_clust['Score Tendência'].mean()
                        
                        if perfil == 'Escuta Ativa':
                            emoji = "🟢"
                            desc = "Tendem a usar mais **Escuta Ativa** (Paráfrase, Empatia, Resumo)"
                        else:
                            emoji = "🟠"
                            desc = "Tendem a usar mais **Persuasão/Influência** (Desconstrução, Reciprocidade, Medo)"
                        
                        st.markdown(f"""
                        {emoji} **{perfil}** (Score médio: {score_medio:.1f}%)
                        - Negociadores: {negociadores}
                        - Padrão: {desc}
                        """)
        
        except ImportError as e:
            st.error(f"❌ Erro ao importar módulo: {str(e)}")
        except Exception as e:
            st.error(f"❌ Erro na análise: {str(e)[:200]}")

    st.markdown("---")

    # ============================================================
    # SUMARIZAÇÃO DE FUNÇÕES E ENTRADA DE DADOS
    # ============================================================
    st.markdown("""
    <div class='info-card'>
    <h5 style='color: #FFD700; margin-top: 0;'>Sumarização de Funções e Entrada de Dados</h5>
    <p style='font-size:0.9rem; color:#bbb;'>
    Análise assistida por IA dos registros de funções, problemas identificados,
    ações corretivas e práticas promissoras das APAs filtradas.
    </p>
    </div>
    """, unsafe_allow_html=True)

    col_sum_left, col_sum_center, col_sum_right = st.columns([1, 1, 1])
    with col_sum_center:
        is_sum_funcoes = render_toggle_button(
            label="✔️ Abrir Sumarização de Funções",
            session_key="sum_funcoes_historico",
            button_key="btn_sum_funcoes_historico"
        )

    st.markdown("---")

    if is_sum_funcoes:
        cache_key_funcoes = f"sum_funcoes_{filtro_neg_g}_{len(df_quali_filt)}"

        if cache_key_funcoes not in st.session_state:
            with st.spinner("Analisando registros de funções com IA..."):
                try:
                    import ia_link

                    # Campos de funções a coletar
                    FUNCOES_CAMPOS = {
                        "Negociador Principal": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR PRINCIPAL",
                            "problema":   "FUNÇÕES: NEGOCIADOR PRINCIPAL - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: NEGOCIADOR PRINCIPAL - AÇÕES CORRETIVAS ADOTADAS",
                            "praticas":   "FUNÇÕES: NEGOCIADOR PRINCIPAL - PRÁTICAS PROMISSORAS",
                        },
                        "Negociador Secundário": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR SECUNDÁRIO",
                            "problema":   "FUNÇÕES: NEGOCIADOR SECUNDÁRIO - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: NEGOCIADOR SECUNDÁRIO - AÇÕES CORRETIVAS ADOTADAS",
                            "praticas":   "FUNÇÕES: NEGOCIADOR SECUNDÁRIO - PRÁTICAS PROMISSORAS",
                        },
                        "Negociador Anotador": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR ANOTADOR",
                            "problema":   "FUNÇÕES: NEGOCIADOR ANOTADOR - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: NEGOCIADOR ANOTADOR - AÇÕES CORRETIVAS ADOTADAS",
                            "praticas":   "FUNÇÕES: NEGOCIADOR ANOTADOR - PRÁTICAS PROMISSORAS",
                        },
                        "Negociador Líder": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR LÍDER",
                            "problema":   "FUNÇÕES: NEGOCIADOR LÍDER - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: NEGOCIADOR LÍDER - AÇÕES CORRETIVAS ADOTADAS",
                            "praticas":   "FUNÇÕES: NEGOCIADOR LÍDER - PRÁTICAS PROMISSORAS",
                        },
                        "Auxiliar de Logística": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR AUXILIAR DE LOGÍSTICA",
                            "problema":   "FUNÇÕES: AUXILIAR DE LOGÍSTICA - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: AUXILIAR DE LOGÍSTICA - AÇÕES CORRETIVAS",
                            "praticas":   "FUNÇÕES: AUXILIAR DE LOGÍSTICA - PRÁTICAS PROMISSORAS",
                        },
                        "Auxiliar de Informações": {
                            "descricao":  "FUNÇÕES: NEGOCIADOR AUXILIAR DE INFORMAÇÕES",
                            "problema":   "FUNÇÕES: AUXILIAR DE INFORMAÇÕES - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: AUXILIAR DE INFORMAÇÕES - AÇÕES CORRETIVAS",
                            "praticas":   "FUNÇÕES: AUXILIAR DE INFORMAÇÕES - PRÁTICAS PROMISSORAS",
                        },
                        "Profissional de Saúde Mental": {
                            "descricao":  "FUNÇÕES: PROFISSIONAL DE SAÚDE MENTAL",
                            "problema":   "FUNÇÕES: PROFISSIONAL DE SAÚDE MENTAL - PROBLEMA IDENTIFICADO",
                            "acoes":      "FUNÇÕES: PROFISSIONAL DE SAÚDE MENTAL - AÇÕES CORRETIVAS ADOTADAS",
                            "praticas":   "FUNÇÕES: PROFISSIONAL DE SAÚDE MENTAL - PRÁTICAS PROMISSORAS",
                        },
                    }

                    resumos_funcoes = {}

                    for funcao, campos in FUNCOES_CAMPOS.items():
                        textos = {"descricao": [], "problema": [], "acoes": [], "praticas": []}

                        for _, row in df_quali_filt.iterrows():
                            for chave, col in campos.items():
                                if col in df_quali_filt.columns:
                                    val = limpar_valor(row.get(col, ''))
                                    if val and val not in ['N/D', 'nan', '']:
                                        textos[chave].append(val)

                        # Só gera sumarização se houver conteúdo
                        tem_conteudo = any(len(v) > 0 for v in textos.values())
                        if not tem_conteudo:
                            resumos_funcoes[funcao] = None
                            continue

                        texto_consolidado = ""
                        if textos["descricao"]:
                            texto_consolidado += f"DESCRIÇÕES ({len(textos['descricao'])} registros):\n"
                            texto_consolidado += "\n".join(f"- {t}" for t in textos["descricao"]) + "\n\n"
                        if textos["problema"]:
                            texto_consolidado += f"PROBLEMAS IDENTIFICADOS ({len(textos['problema'])} registros):\n"
                            texto_consolidado += "\n".join(f"- {t}" for t in textos["problema"]) + "\n\n"
                        if textos["acoes"]:
                            texto_consolidado += f"AÇÕES CORRETIVAS ({len(textos['acoes'])} registros):\n"
                            texto_consolidado += "\n".join(f"- {t}" for t in textos["acoes"]) + "\n\n"
                        if textos["praticas"]:
                            texto_consolidado += f"PRÁTICAS PROMISSORAS ({len(textos['praticas'])} registros):\n"
                            texto_consolidado += "\n".join(f"- {t}" for t in textos["praticas"]) + "\n\n"

                        prompt = f"""Você é um analista especializado em negociação tática de alto risco (GATE/PMESP).
Analise os registros consolidados abaixo da função {funcao} em {len(df_quali_filt)} APAs.

{texto_consolidado}

Gere uma sumarização estruturada com:
1. **Padrão de Atuação** — como essa função tem sido desempenhada
2. **Problemas Recorrentes** — principais dificuldades identificadas
3. **Ações Corretivas Adotadas** — o que a equipe tem feito para corrigir
4. **Práticas Promissoras** — o que está funcionando bem
5. **Recomendação** — 1 ação prioritária para desenvolvimento desta função

Seja direto e objetivo. Use linguagem técnica operacional."""

                        try:
                            resumo = ia_link.chamar_openai_simples(prompt)
                            resumos_funcoes[funcao] = resumo
                        except Exception:
                            resumos_funcoes[funcao] = "⚠️ Não foi possível gerar sumarização para esta função."

                    st.session_state[cache_key_funcoes] = resumos_funcoes

                except Exception as e:
                    st.error(f"❌ Erro ao gerar sumarização: {str(e)[:100]}")
                    st.session_state[cache_key_funcoes] = {}

        resumos_funcoes = st.session_state.get(cache_key_funcoes, {})

        if resumos_funcoes:
            funcoes_com_dados = {k: v for k, v in resumos_funcoes.items() if v}

            if not funcoes_com_dados:
                st.warning("⚠️ Nenhuma função possui registros suficientes nas APAs filtradas.")
            else:
                tabs_funcoes = st.tabs([f"👤 {f}" for f in funcoes_com_dados.keys()])
                for tab, (funcao, resumo) in zip(tabs_funcoes, funcoes_com_dados.items()):
                    with tab:
                        st.markdown(f"""
                        <div class='info-card'>
                        <h5 style='color: #FFD700; margin-top: 0;'>👤 {funcao}</h5>
                        </div>
                        """, unsafe_allow_html=True)
                        st.markdown(f"<div style='font-size:0.9rem; line-height:1.6'>{resumo}</div>",
                                    unsafe_allow_html=True)

        st.markdown("---")

    # ============================================================
    # SÍNTESE INTERPRETATIVA POR IA
    # ============================================================
    st.markdown("""
    <div class='info-card'>
    <h5 style='color: #FFD700; margin-top: 0;'>Síntese Interpretativa Assistida por Inteligência Artificial</h5>
    <p style='font-size:1.1rem;color:#ddd;'>
    A interpretação da IA é colaborativa e NÃO substitui a análise e compreensão do Avaliador/Negociador.
    Exige constante aprimoramento de instruções.
    </p>
    </div>
    """, unsafe_allow_html=True)

    if st.button("✔ GERAR RELATÓRIO INTERPRETADO POR IA"):
        with st.spinner("✔️ Coletando dados reais e gerando interpretações..."):
            try:
                import ia_estatistica

                # ═══════════════════════════════════════════════════════
                # COLETA 1: METADADOS DA AMOSTRA
                # Por que: a IA precisa saber a composição da amostra
                #          (quantas ocorrências, tipos, modalidades, etc.)
                # Como:    lê diretamente do df_quali_filt com value_counts()
                # ═══════════════════════════════════════════════════════
                metadados = {"n_ocorrencias": len(df_quali_filt)}

                campos_meta = {
                    'Resolução': 'resolucoes',
                    'Tipologia': 'tipologias',
                    'Modalidade do incidente': 'modalidades',
                    'Sexo do Causador': 'sexo_causador',
                    'Uniforme Usado': 'uniforme',
                    'Forma de Transição': 'forma_transicao',
                }

                for col, chave in campos_meta.items():
                    if col in df_quali_filt.columns:
                        serie = df_quali_filt[col].apply(
                            lambda x: x[0] if isinstance(x, list) and len(x) > 0 else str(x)
                        )
                        serie = serie[~serie.isin(["N/D", "nan", "", "None"])]
                        if not serie.empty:
                            metadados[chave] = serie.value_counts().to_dict()

                # ═══════════════════════════════════════════════════════
                # COLETA 2: RANKING DE TÉCNICAS
                # Por que: a IA precisa saber quais técnicas são mais usadas
                # Como:    recria o df_tec filtrado com os mesmos filtros
                #          do painel e calcula value_counts()
                # ═══════════════════════════════════════════════════════
                ranking_tecnicas = {}
                _df_tec_ia = pd.DataFrame()

                try:
                    _df_tec_ia = df_tec.copy()

                    # Aplicar filtros de limpeza (mesma lógica do painel)
                    if "Negociador Principal do incidente crítico" in _df_tec_ia.columns:
                        _df_tec_ia["_Neg"] = _df_tec_ia["Negociador Principal do incidente crítico"].apply(limpar_valor)
                    if "Tipologia do incidente crítico" in _df_tec_ia.columns:
                        _df_tec_ia["_Tip"] = _df_tec_ia["Tipologia do incidente crítico"].apply(limpar_valor)
                    if "Modalidade do incidente crítico" in _df_tec_ia.columns:
                        _df_tec_ia["_Mod"] = _df_tec_ia["Modalidade do incidente crítico"].apply(limpar_valor)

                    # Aplicar mesmos filtros do painel
                    if filtro_neg_g != "Todos" and "_Neg" in _df_tec_ia.columns:
                        _df_tec_ia = _df_tec_ia[_df_tec_ia["_Neg"] == filtro_neg_g]
                    if filtro_tip_g != "Todas" and "_Tip" in _df_tec_ia.columns:
                        _df_tec_ia = _df_tec_ia[_df_tec_ia["_Tip"] == filtro_tip_g]
                    if filtro_mod_g != "Todas" and "_Mod" in _df_tec_ia.columns:
                        _df_tec_ia = _df_tec_ia[_df_tec_ia["_Mod"] == filtro_mod_g]

                    col_t = next(
                        (c for c in ["TÉCNICAS", "TECNICAS", "TÉCNICA", "TECNICA"]
                         if c in _df_tec_ia.columns),
                        None,
                    )

                    if col_t and not _df_tec_ia.empty:
                        freq = _df_tec_ia[col_t].value_counts()
                        ranking_tecnicas = {
                            "frequencias": freq.to_dict(),
                            "total_usos": int(freq.sum()),
                            "n_tecnicas_distintas": int(len(freq)),
                            "tecnica_mais_usada": str(freq.index[0]),
                            "frequencia_mais_usada": int(freq.iloc[0]),
                            "tecnica_menos_usada": str(freq.index[-1]),
                            "frequencia_menos_usada": int(freq.iloc[-1]),
                        }
                except Exception:
                    pass

                # ═══════════════════════════════════════════════════════
                # COLETA 3: EFETIVIDADE DAS TÉCNICAS
                # Por que: a IA precisa saber o score de cada técnica
                #          (positivas vs negativas = efetiva ou não)
                # Como:    reutiliza _calcular_efetividade_tecnicas (canônico)
                # ═══════════════════════════════════════════════════════
                efetividade = {}

                try:
                    if col_t and not _df_tec_ia.empty:
                        col_reacao = next(
                            (c for c in _df_tec_ia.columns if 'ATITUDE' in c.upper()),
                            None,
                        )

                        if col_reacao:
                            df_res_ia, totais_ia = _calcular_efetividade_tecnicas(
                                _df_tec_ia, col_t, col_reacao
                            )

                            if not df_res_ia.empty:
                                resumo_ef = [
                                    {
                                        "tecnica": str(row["Técnica"]),
                                        "total": int(row["Total"]),
                                        "observados": int(row["Observados"]),
                                        "positivas": int(row["Positivas"]),
                                        "neutras": int(row["Neutras"]),
                                        "negativas": int(row["Negativas"]),
                                        "inaudivel": int(row["Inaudível"]),
                                        "score": float(row["Score"]) if pd.notna(row["Score"]) else None,
                                        "score_ajustado": float(row["Score Ajustado"]) if pd.notna(row["Score Ajustado"]) else None,
                                    }
                                    for _, row in df_res_ia.iterrows()
                                ]

                                efetividade = {
                                    "por_tecnica": resumo_ef,
                                    "score_geral": totais_ia["score_geral"],
                                    "total_usos": totais_ia["total_usos"],
                                    "observados_total": totais_ia["observados_total"],
                                    "total_positivas": totais_ia["total_positivas"],
                                    "total_negativas": totais_ia["total_negativas"],
                                    "total_neutras": totais_ia["total_neutras"],
                                    "total_inaudivel": totais_ia["total_inaudivel"],
                                }

                                elegiveis = [
                                    r for r in resumo_ef
                                    if r["score_ajustado"] is not None and r["observados"] >= 5
                                ] or [
                                    r for r in resumo_ef
                                    if r["score_ajustado"] is not None and r["observados"] >= 2
                                ] or [
                                    r for r in resumo_ef if r["score_ajustado"] is not None
                                ]
                                if elegiveis:
                                    efetividade["tecnica_mais_efetiva"] = elegiveis[0]["tecnica"]
                                    efetividade["score_mais_efetiva"] = elegiveis[0]["score"]
                                    efetividade["tecnica_menos_efetiva"] = elegiveis[-1]["tecnica"]
                                    efetividade["score_menos_efetiva"] = elegiveis[-1]["score"]
                except Exception:
                    pass

                # ═══════════════════════════════════════════════════════
                # COLETA 4: CONVERGÊNCIA TEMÁTICA
                # Por que: mede quanto negociador e causador falam dos
                #          mesmos temas (sincronização de comunicação)
                # Como:    reutiliza _calcular_metricas_convergencia_serie
                # ═══════════════════════════════════════════════════════
                convergencia_dados = {}

                try:
                    col_texto_c = 'TRANSCRIÇÃO DO CAUSADOR'
                    col_texto_np = 'TRANSCRIÇÃO DO NEGOCIADOR PRINCIPAL'

                    if col_texto_c in df_quali_filt.columns and col_texto_np in df_quali_filt.columns:
                        df_conv_ia, meta_conv_ia = _calcular_metricas_convergencia_serie(df_quali_filt)

                        if not df_conv_ia.empty:
                            convs = df_conv_ia['Convergencia'].values
                            dp_ia = float(df_conv_ia['Convergencia'].std(ddof=1)) if len(convs) > 1 else 0.0
                            s_const_ia = df_conv_ia['Convergencia_Construtiva'].dropna()
                            s_redir_ia = df_conv_ia['Redirecionamento_Tematico'].dropna()
                            convergencia_dados = {
                                "media": round(float(np.mean(convs)), 1),
                                "mediana": round(float(np.median(convs)), 1),
                                "desvio_padrao": round(dp_ia, 1),
                                "convergencia_construtiva_media": round(float(s_const_ia.mean()), 1) if not s_const_ia.empty else None,
                                "taxa_redirecionamento_tematico_pct": round(float(s_redir_ia.mean() * 100), 1) if not s_redir_ia.empty else None,
                                "pontos_cegos_medio": round(float(df_conv_ia['Pontos_Cegos'].mean()), 1),
                                "cobertura_jaccard_media": round(float(df_conv_ia['Cobertura_Jaccard'].mean()), 1),
                                "alinhamento_comuns_media": round(float(df_conv_ia['Alinhamento_Comuns'].mean()), 1),
                                "minimo": round(float(np.min(convs)), 1),
                                "maximo": round(float(np.max(convs)), 1),
                                "amplitude": round(float(np.max(convs) - np.min(convs)), 1),
                                "n_apas_analisadas": int(len(convs)),
                                "n_apas_total_filtro": meta_conv_ia['n_total_filtro'],
                            }
                except Exception:
                    pass

                # ═══════════════════════════════════════════════════════
                # COLETA 5: REGRESSÃO MULTIVARIADA
                # Por que: identifica quais fatores predizem redução
                #          de agressividade (controle estatístico)
                # Como:    usa funções do módulo analise para calcular
                #          deltas, ajustar modelo e extrair diagnósticos
                # ═══════════════════════════════════════════════════════
                regressao_dados = {}

                try:
                    col_agr_princ_ch = analise.achar_coluna(df_quali_filt, "Principal", "Agressividade", "Chegada")
                    col_agr_princ_en = analise.achar_coluna(df_quali_filt, "Principal", "Agressividade", "Encerramento")
                    col_agr_sec_ch = analise.achar_coluna(df_quali_filt, "Secundário", "Agressividade", "Chegada")
                    col_agr_sec_en = analise.achar_coluna(df_quali_filt, "Secundário", "Agressividade", "Encerramento")
                    col_agr_lider_ch = analise.achar_coluna(df_quali_filt, "Líder", "Agressividade", "Chegada")
                    col_agr_lider_en = analise.achar_coluna(df_quali_filt, "Líder", "Agressividade", "Encerramento")
                    col_recep_princ_ch = analise.achar_coluna(df_quali_filt, "Principal", "Receptividade", "Chegada")

                    colunas_reg = [col_agr_princ_ch, col_agr_princ_en, col_agr_sec_ch,
                                   col_agr_sec_en, col_agr_lider_ch, col_agr_lider_en]

                    if all(colunas_reg):
                        df_reg = analise.calcular_delta_agressividade_consenso(
                            df_quali_filt,
                            col_agr_princ_ch, col_agr_princ_en,
                            col_agr_sec_ch, col_agr_sec_en,
                            col_agr_lider_ch, col_agr_lider_en
                        )

                        df_modelo, erro = analise.preparar_dados_regressao(
                            df_reg,
                            col_tempo="Tempo de Negociação Real",
                            col_negociador="Negociador Principal do incidente crítico",
                            col_tipologia="Tipologia",
                            col_modalidade="Modalidade",
                            col_resolucao="Resolução",
                            col_recep_chegada=col_recep_princ_ch
                        )

                        if not erro:
                            resultado_mod, erro_mod = analise.ajustar_regressao_linear(df_modelo)

                            if not erro_mod:
                                diags = analise.diagnosticos_qualidade(resultado_mod)
                                df_coef = analise.extrair_coeficientes_significativos(resultado_mod)

                                regressao_dados = {
                                    "n": int(resultado_mod['n']),
                                    "r2": round(float(resultado_mod['r2']), 4),
                                    "r2_adj": round(float(resultado_mod['r2_adj']), 4),
                                    "p_f": round(float(resultado_mod['p_f']), 6),
                                    "modelo_significativo": bool(resultado_mod['p_f'] < 0.05),
                                    "coeficientes": df_coef.to_dict('records'),
                                    "diagnosticos": {
                                        "normalidade_p": round(float(diags['normalidade']['p_value']), 4),
                                        "normalidade_ok": bool(diags['normalidade']['p_value'] > 0.05),
                                        "normalidade_texto": diags['normalidade']['interpretacao'],
                                        "homocedasticidade_p": round(float(diags['homocedasticidade']['p_value']), 4),
                                        "homocedasticidade_ok": bool(diags['homocedasticidade']['p_value'] > 0.05),
                                        "homocedasticidade_texto": diags['homocedasticidade']['interpretacao'],
                                        "vif_max": round(float(diags['colinearidade']['vif_max']), 2),
                                        "vif_ok": bool(diags['colinearidade']['vif_max'] < 5),
                                        "vif_texto": diags['colinearidade']['interpretacao'],
                                    },
                                    "deltas_medios": {
                                        "principal": round(float(df_reg['delta_princ'].dropna().mean()), 2),
                                        "secundario": round(float(df_reg['delta_sec'].dropna().mean()), 2),
                                        "lider": round(float(df_reg['delta_lider'].dropna().mean()), 2),
                                        "consenso": round(float(df_reg['delta_consenso'].dropna().mean()), 2),
                                    }
                                }
                except Exception:
                    pass

                # ═══════════════════════════════════════════════════════
                # COLETA 6: PERFIL DE NEGOCIADORES
                # Por que: compara estilos (Escuta Ativa vs Persuasão),
                #          testes estatísticos e agrupamento K-means
                # Como:    usa analisar_perfil_negociadores() do módulo
                # ═══════════════════════════════════════════════════════
                perfil_dados = {}

                try:
                    from analise import analisar_perfil_negociadores

                    _df_tec_perfil = st.session_state.get("df_tec", pd.DataFrame())
                    if _df_tec_perfil.empty and not df_tec.empty:
                        _df_tec_perfil = df_tec.copy()

                    if not _df_tec_perfil.empty:
                        res_perfil = analisar_perfil_negociadores(_df_tec_perfil)

                        df_res = res_perfil['df_resultado']
                        _anova = res_perfil['anova']
                        _chi2 = res_perfil['chi2']

                        perfil_por_negociador = []
                        for _, row in df_res.iterrows():
                            entry = {
                                "negociador": str(row.get('Negociador', 'N/D')),
                                "score_tendencia": round(float(row.get('Score Tendência', 0)), 1),
                                "cluster": int(row.get('Cluster', 0)),
                            }
                            if 'Perfil_Cluster' in row.index:
                                entry["perfil_cluster"] = str(row['Perfil_Cluster'])
                            if 'Efetividade Escuta' in row.index:
                                entry["efetividade_escuta"] = round(float(row['Efetividade Escuta']), 1)
                            if 'Efetividade Persuasão' in row.index:
                                entry["efetividade_persuasao"] = round(float(row['Efetividade Persuasão']), 1)
                            perfil_por_negociador.append(entry)

                        perfil_dados = {
                            "negociadores": perfil_por_negociador,
                            "n_clusters": 2,
                        }

                        if _anova:
                            perfil_dados["anova"] = {
                                "f_statistic": _anova.get('f_statistic', 'N/D'),
                                "p_value": _anova.get('p_value', 'N/D'),
                                "significativo": _anova.get('significativo', False),
                                "interpretacao": _anova.get('interpretacao', ''),
                            }

                        if _chi2:
                            perfil_dados["chi2"] = {
                                "chi2_statistic": _chi2.get('chi2_statistic', 'N/D'),
                                "p_value": _chi2.get('p_value', 'N/D'),
                                "df": _chi2.get('df', 'N/D'),
                                "significativo": _chi2.get('significativo', False),
                                "interpretacao": _chi2.get('interpretacao', ''),
                            }
                except Exception:
                    pass

                # ═══════════════════════════════════════════════════════
                # MONTAR PAYLOAD E CHAMAR IA
                # ═══════════════════════════════════════════════════════
                payload_ia = ia_estatistica.coletar_payload_serie_historica(
                    n_ocorrencias=len(df_quali_filt),
                    metadados=metadados,
                    ranking_tecnicas=ranking_tecnicas,
                    efetividade=efetividade,
                    convergencia=convergencia_dados,
                    regressao=regressao_dados,
                    perfil_negociadores=perfil_dados,
                )

                relatorio = ia_estatistica.gerar_relatorio_com_ia(payload_ia)

                # ═══════════════════════════════════════════════════════
                # RENDERIZAR RESULTADO
                # ═══════════════════════════════════════════════════════
                if "erro" in relatorio:
                    st.error(f"Erro na geração do relatório: {relatorio['erro']}")
                    with st.expander("🔍 Ver dados enviados para a IA"):
                        st.json(payload_ia)
                else:
                    st.success("✔ Relatório gerado com sucesso!")

                    # ── 6 SEÇÕES DA IA ────────────────────────────
                    st.markdown(relatorio.get("panorama_amostra", "N/D"))
                    st.markdown("---")

                    st.markdown(relatorio.get("ranking_efetividade", "N/D"))
                    st.markdown("---")

                    st.markdown(relatorio.get("convergencia_tematica", "N/D"))
                    st.markdown("---")

                    st.markdown(relatorio.get("analise_multivariada", "N/D"))
                    st.markdown("---")

                    st.markdown(relatorio.get("perfil_negociadores", "N/D"))
                    st.markdown("---")

                    st.markdown(relatorio.get("sintese_limitacoes", "N/D"))

                    # ── EXPANDER COM PAYLOAD (DEBUG) ──────────────
                    with st.expander("🔍 Ver dados enviados para a IA"):
                        st.json(payload_ia)

                    # ── EXPORTAR PDF ──────────────────────────────
                    st.markdown("---")
                    st.markdown("### 📥 Exportar Relatório em PDF")

                    try:
                        from fpdf import FPDF
                        import unicodedata as _ud

                        pdf_hist = FPDF()
                        pdf_hist.add_page()

                        # Cabeçalho
                        pdf_hist.set_fill_color(249, 115, 22)
                        pdf_hist.rect(0, 0, 210, 35, 'F')
                        pdf_hist.set_font("Arial", "B", 14)
                        pdf_hist.set_text_color(255, 255, 255)
                        pdf_hist.cell(0, 12, "ANALISE ESTATISTICA - SERIE HISTORICA", ln=True, align="C")
                        pdf_hist.set_font("Arial", "I", 10)
                        pdf_hist.cell(0, 8, "Relatório Assistido por Inteligencia Artificial para Apoio Decisorio", ln=True, align="C")

                        # Conteúdo — cada seção vira um bloco no PDF
                        secoes_pdf = [
                            ("Panorama da Amostra", "panorama_amostra"),
                            ("Ranking e Efetividade", "ranking_efetividade"),
                            ("Convergencia Tematica", "convergencia_tematica"),
                            ("Analise Multivariada", "analise_multivariada"),
                            ("Perfil dos Negociadores", "perfil_negociadores"),
                            ("Sintese Final e Limitacoes", "sintese_limitacoes"),
                        ]

                        pdf_hist.ln(10)
                        pdf_hist.set_text_color(0, 0, 0)

                        for titulo_secao, chave_secao in secoes_pdf:
                            pdf_hist.set_font("Arial", "B", 12)
                            pdf_hist.cell(0, 8, titulo_secao, ln=True)
                            pdf_hist.set_font("Arial", "", 9)

                            texto_bruto = relatorio.get(chave_secao, "N/D")
                            # Remove markdown e normaliza para ASCII (compatível com FPDF)
                            texto_limpo = texto_bruto.replace("###", "").replace("**", "").replace("- ", "  * ")
                            texto_limpo = _ud.normalize('NFKD', texto_limpo).encode('ASCII', 'ignore').decode('ASCII')
                            pdf_hist.multi_cell(0, 5, txt=texto_limpo)
                            pdf_hist.ln(3)

                        pdf_saida = pdf_hist.output(dest="S")
                        if isinstance(pdf_saida, str):
                            pdf_bytes = pdf_saida.encode('latin-1', errors='replace')
                        else:
                            pdf_bytes = bytes(pdf_saida)

                        st.download_button(
                            label="📥 Baixar Relatório (PDF)",
                            data=pdf_bytes,
                            file_name="Relatorio_Serie_Historica_GATE.pdf",
                            mime="application/pdf"
                        )
                    except Exception as e:
                        st.warning(f"⚠️ Erro ao gerar PDF: {str(e)[:100]}")

            except ImportError as e:
                st.error(f"⚠️ Módulo não encontrado: {str(e)}")
            except Exception as e:
                st.error(f"🚨 Erro na geração do relatório: {str(e)[:200]}")

    st.markdown("---")
    st.markdown("""
    <div class='info-card'>
    <h5 style='color: #FFD700; margin-top: 0;'>Estatísticas de Apontamentos & Diferenças (Antes x Depois)</h5>
    <p style='font-size:1.1rem;color:#ddd;'>
    Acompanhamento dos apontamentos nas 7 fases, correções ortográficas, técnicas não apontadas ou com discordância e tendências por negociador.
    </p>
    </div>
    """, unsafe_allow_html=True)

    with st.expander("✔ Abrir Estatísticas de Apontamentos & Diferenças", expanded=False):
        stats_ap = apontamentos.analisar_apontamentos_estatisticas(df_quali_filt)
        m1, m2, m3, m4 = st.columns(4)
        with m1:
            st.metric("APAs no Recorte", stats_ap["total_apas"])
        with m2:
            st.metric("APA Finalizadas", stats_ap["total_finalizadas"])
        with m3:
            st.metric("Pendentes de Apontamentos", stats_ap["total_pendentes"])
        with m4:
            st.metric("Fases Apontadas / Diffs", f"{stats_ap['total_fases_apontadas']} / {stats_ap['apas_com_diff']}")

        df_ap_tipos = stats_ap.get("df_apontamentos_tipos", pd.DataFrame())
        df_ap_fases = stats_ap.get("df_apontamentos_por_fase", pd.DataFrame())
        df_ap_resumo = stats_ap.get("df_resumo_apontamentos", pd.DataFrame())

        if not df_ap_tipos.empty or not df_ap_resumo.empty:
            st.markdown("---")
            st.markdown("##### Principais Apontamentos Registrados (Múltipla Escolha)")
            col_ap1, col_ap2 = st.columns(2)
            with col_ap1:
                if not df_ap_tipos.empty:
                    fig_ap_t = px.bar(
                        df_ap_tipos,
                        x="Ocorrências",
                        y="Tipo de Apontamento",
                        orientation="h",
                        color="Tipo de Apontamento",
                        text_auto=True,
                    )
                    fig_ap_t.update_layout(showlegend=False, height=300, yaxis={"categoryorder": "total ascending"})
                    st.plotly_chart(fig_ap_t, use_container_width=True)
                    st.dataframe(df_ap_tipos, use_container_width=True, hide_index=True)
                else:
                    st.caption("Nenhum tipo de apontamento classificado ainda.")
            with col_ap2:
                if not df_ap_fases.empty:
                    st.markdown("**Apontamentos por Fase**")
                    fig_ap_f = px.bar(
                        df_ap_fases,
                        x="Fase",
                        y="Apontamentos",
                        text_auto=True,
                    )
                    fig_ap_f.update_layout(showlegend=False, height=300)
                    st.plotly_chart(fig_ap_f, use_container_width=True)
                if not df_ap_resumo.empty:
                    st.markdown("**Resumo dos Apontamentos**")
                    st.dataframe(df_ap_resumo, use_container_width=True, hide_index=True)

        st.markdown("---")
        if stats_ap["apas_com_diff"] == 0:
            st.info(
                "Ainda não há registros de diferenças antes/depois neste recorte. "
                "Ao marcar uma APA como Pendente e revisar/editar na aba **Entrada de Dados → Apontamentos**, "
                "as estatísticas aparecerão aqui automaticamente."
            )
        else:
            df_tipos = stats_ap["df_tipos_alteracao"]
            if not df_tipos.empty:
                st.markdown("##### O que é mais alterado")
                fig_tipos = px.bar(
                    df_tipos,
                    x="Tipo de Alteração",
                    y="Quantidade",
                    color="Tipo de Alteração",
                    text_auto=True,
                )
                fig_tipos.update_layout(showlegend=False, height=340)
                st.plotly_chart(fig_tipos, use_container_width=True)

            col_tec_f, col_neg_f = st.columns(2)
            with col_tec_f:
                st.markdown("##### Técnicas Não Identificadas / Trocadas")
                df_tf = stats_ap["df_tecnicas_nao_identificadas"]
                if not df_tf.empty:
                    st.dataframe(df_tf, use_container_width=True, hide_index=True)
                else:
                    st.caption("Sem falhas de identificação de técnicas registradas.")

                df_tr = stats_ap["df_trocas_frequentes"]
                if not df_tr.empty:
                    st.markdown("##### Trocas Frequentes (De → Para)")
                    st.dataframe(df_tr, use_container_width=True, hide_index=True)

            with col_neg_f:
                st.markdown("##### Desempenho por Negociador Principal")
                df_nf = stats_ap["df_por_negociador"]
                if not df_nf.empty:
                    st.dataframe(df_nf, use_container_width=True, hide_index=True)
                else:
                    st.caption("Sem dados por negociador.")

            testes = stats_ap.get("testes") or {}
            if testes:
                st.markdown("##### Testes de Tendência vs Aleatoriedade")
                for nome_teste, info in testes.items():
                    label_t = {
                        "tecnicas_aleatoriedade": "Distribuição entre Técnicas",
                        "negociadores_aleatoriedade": "Distribuição entre Negociadores",
                        "tendencia_temporal": "Tendência Temporal",
                    }.get(nome_teste, nome_teste)
                    st.write(f"- **{label_t}:** {info.get('conclusao')} (`p = {info.get('p_valor')}`)")

        st.markdown("---")
        col_rel_btn, col_rel_dl = st.columns([1.4, 1])
        with col_rel_btn:
            if st.button(
                "📄 Gerar Relatório Consolidado de Alterações (Treinamentos)",
                use_container_width=True,
                key="btn_gerar_relatorio_treinamento",
            ):
                st.session_state["relatorio_treinamento_apontamentos"] = (
                    apontamentos.gerar_relatorio_treinamento(df_quali_filt)
                )

        rel_md = st.session_state.get("relatorio_treinamento_apontamentos")
        if rel_md:
            with col_rel_dl:
                st.download_button(
                    "⬇️ Baixar Relatório (.md)",
                    data=rel_md.encode("utf-8"),
                    file_name=f"relatorio_apontamentos_treinamento_{date.today().isoformat()}.md",
                    mime="text/markdown",
                    use_container_width=True,
                    key="btn_baixar_relatorio_treinamento",
                )
            with st.container(border=True):
                st.markdown(rel_md)

    st.markdown("<div style='margin-bottom: 20px;'></div>", unsafe_allow_html=True)
    st.markdown("""
    <div style='margin-top:20px; margin-bottom:100px; padding:15px; background-color:#111; border-radius:8px;'>
    <p style="color:#bbb; font-size:13px; line-height:1.7; text-align:left;">

    <span style="color:#ffae42; font-weight:700; font-size:14px; letter-spacing:1px;">
    DELTA-NEGOCIAÇÃO — GATE/PMESP
    </span>


    "O maior inimigo do conhecimento não é a ignorância, mas a ilusão do conhecimento."
    — Stephen Hawking.


    “Sem dados, você é apenas mais uma pessoa com opinião.”
    — W. Edwards Deming.


    Empenhados no desenvolvimento de treinamentos e na avaliação dos Negociadores, alicerçados no pensamento técnico-científico e no valor humano, guiados por dados.

    <br>

    <span style="color:#ffae42; font-weight:600;">
    NEGOCIAÇÃO!
    </span>

    <br>

    <span style="color:#777; font-size:11px;">
    Dados confidenciais, de uso exclusivo da equipe de Negociação do Grupo de Ações Táticas Especiais.
    </span>

    </p>

    <hr style="border:none; height:1px; background:linear-gradient(to right, transparent, rgba(255,174,66,0.6), transparent); margin-top:18px; margin-bottom:12px;">

    <div style="text-align:center; font-size:11px; color:#666; line-height:1.5;">
    © 2026 AXIOM - Strategic Intelligence Ltda — Todos os direitos reservados.<br>
    Este sistema é protegido por direitos autorais e legislação aplicável. Reprodução, distribuição, engenharia reversa, modificação ou utilização não autorizada são proibidas.
    </div>
    """, unsafe_allow_html=True)