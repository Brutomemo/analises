# ============================================================
# database.py — conexão Supabase + consultas cacheadas (Streamlit)
# ============================================================

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from supabase import Client, create_client

import utils

ROOT_DIR = Path(__file__).resolve().parent
ENV_LOCAL_PATH = ROOT_DIR / ".env.local"

TABELA_APAS = "apas"
TABELA_TECNICAS = "tecnicas"
CACHE_TTL = 300
PREFIXO_FUNCOES = "FUNÇÕES:"
COLUNAS_NEGOCIADORES_DB: tuple[str, ...] = (
    "negociador_principal",
    "negociador_secundario",
    "negociador_anotador",
    "negociador_lider",
    "negociador_aux_info",
    "negociador_aux_log",
    "prof_saude_mental",
)
SELECT_TECNICAS_COM_APA = (
    "*, apas!inner(id_numero, id, negociador_principal, tipologia, modalidade_incidente)"
)

MAPA_LEGADO_PARA_APA: dict[str, str] = {
    legacy: db for db, legacy in {
        "id_numero": "ID",
        "data_ocorrencia": "Data da ocorrência",
        "modalidade_incidente": "Modalidade do incidente",
        "tipologia": "Tipologia",
        "motivacao": "Motivação",
        "forma_transicao": "Forma de Transição",
        "resolucao": "Resolução",
        "negociador_principal": "Negociador Principal",
        "negociador_secundario": "Negociador Secundário",
        "negociador_anotador": "Negociador Anotador",
        "negociador_lider": "Negociador Líder",
        "negociador_aux_info": "Negociador Auxiliar de Informações",
        "negociador_aux_log": "Negociador Auxiliar de Logística",
        "prof_saude_mental": "Profissional de Saúde Mental",
        "percep_agr_principal_chegada": "12 - PERCEPÇÕES DO NEGOCIADOR PRINCIPAL SOBRE A AGRESSIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_agr_secundario_chegada": "12 - PERCEPÇÕES DO NEGOCIADOR SECUNDÁRIO SOBRE A AGRESSIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_agr_terceiro_chegada": "12 - PERCEPÇÕES DO NEGOCIADOR LÍDER SOBRE A AGRESSIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_rec_principal_chegada": "13 - PERCEPÇÕES DO NEGOCIADOR PRINCIPAL SOBRE A RECEPTIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_rec_secundario_chegada": "13 - PERCEPÇÕES DO NEGOCIADOR SECUNDÁRIO SOBRE A RECEPTIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_rec_terceiro_chegada": "13 - PERCEPÇÕES DO NEGOCIADOR LÍDER SOBRE A RECEPTIVIDADE DO  CAUSADOR NA CHEGADA À OCORRÊNCIA",
        "percep_agr_principal_encerramento": "24 - PERCEPÇÕES DO NEGOCIADOR PRINCIPAL SOBRE A AGRESSIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "percep_agr_secundario_encerramento": "24 - PERCEPÇÕES DO NEGOCIADOR SECUNDÁRIO SOBRE A AGRESSIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "percep_agr_terceiro_encerramento": "24 - PERCEPÇÕES DO NEGOCIADOR LÍDER SOBRE A AGRESSIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "percep_rec_principal_encerramento": "25 - PERCEPÇÕES DO NEGOCIADOR PRINCIPAL SOBRE A RECEPTIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "percep_rec_secundario_encerramento": "25 - PERCEPÇÕES DO NEGOCIADOR SECUNDÁRIO SOBRE A RECEPTIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "percep_rec_terceiro_encerramento": "25 - PERCEPÇÕES DO NEGOCIADOR LÍDER SOBRE A RECEPTIVIDADE DO  CAUSADOR NO ENCERRAMENTO DA OCORRÊNCIA",
        "transcricao_causador": "TRANSCRIÇÃO DO CAUSADOR",
        "transcricao_principal": "TRANSCRIÇÃO DO NEGOCIADOR PRINCIPAL",
        "transcricao_secundario": "TRANSCRIÇÃO DO NEGOCIADOR SECUNDÁRIO",
        "tempo_negociacao_real_seg": "Tempo de Negociação Real",
        "tempo_negociacao_tatica_seg": "Tempo de Negociação Tática",
        "uniforme_usado": "Uniforme Usado",
        "sexo_causador": "Sexo do Causador",
    }.items()
}

# PostgreSQL (snake_case) → nomes legados esperados pelo app (ex-Airtable)
MAPA_APA_PARA_LEGADO: dict[str, str] = {db: leg for leg, db in MAPA_LEGADO_PARA_APA.items()}


def _carregar_env_local() -> None:
    if not ENV_LOCAL_PATH.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(ENV_LOCAL_PATH)
    except ImportError:
        pass


def _secret(key: str) -> str | None:
    try:
        val = st.secrets.get(key)
        if val:
            return str(val).strip()
    except Exception:
        pass
    return None


def _env(key: str) -> str | None:
    val = os.getenv(key)
    return str(val).strip() if val else None


def resolve_credentials() -> tuple[str, str]:
    """
    Prioridade: st.secrets → variáveis de ambiente (.env.local).
    """
    _carregar_env_local()

    url = (
        _secret("SUPABASE_URL")
        or _secret("NEXT_PUBLIC_SUPABASE_URL")
        or _secret("SUPABASE_PROJECT_URL")
        or _env("SUPABASE_URL")
        or _env("NEXT_PUBLIC_SUPABASE_URL")
        or _env("SUPABASE_PROJECT_URL")
    )
    key = (
        _secret("SUPABASE_KEY")
        or _secret("NEXT_PUBLIC_SUPABASE_ANON_KEY")
        or _secret("SUPABASE_SERVICE_ROLE_KEY")
        or _env("SUPABASE_KEY")
        or _env("NEXT_PUBLIC_SUPABASE_ANON_KEY")
        or _env("SUPABASE_SERVICE_ROLE_KEY")
    )

    if not url or not key:
        raise RuntimeError(
            "Credenciais Supabase não configuradas. "
            "Defina SUPABASE_URL e SUPABASE_KEY (ou NEXT_PUBLIC_*) em st.secrets ou .env.local."
        )
    return url, key


@st.cache_resource
def get_supabase_client() -> Client:
    url, key = resolve_credentials()
    return create_client(url, key)


def limpar_cache() -> None:
    fetch_apas.clear()
    fetch_tecnicas.clear()
    fetch_tecnicas_com_apa.clear()


def invalidar_cache_completo() -> None:
    """Limpa cache Supabase e session caches do Streamlit."""
    limpar_cache()
    st.cache_data.clear()


@st.cache_data(ttl=CACHE_TTL)
def fetch_apas() -> pd.DataFrame:
    """Retorna todas as APAs registradas (colunas snake_case do PostgreSQL)."""
    client = get_supabase_client()
    response = client.table(TABELA_APAS).select("*").execute()
    return pd.DataFrame(response.data or [])


@st.cache_data(ttl=CACHE_TTL)
def fetch_tecnicas() -> pd.DataFrame:
    """Retorna todas as técnicas gravadas (colunas snake_case)."""
    client = get_supabase_client()
    response = client.table(TABELA_TECNICAS).select("*").execute()
    return pd.DataFrame(response.data or [])


def _formatar_vinculo_apa(id_numero: Any) -> str | None:
    """Formato exibido no app (ID_Busca): APA 006."""
    if id_numero is None:
        return None
    try:
        if pd.isna(id_numero):
            return None
    except (TypeError, ValueError):
        pass
    return f"APA {int(id_numero):03d}"


def _flatten_tecnicas_join(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Achata resposta PostgREST `tecnicas` + `apas` aninhado."""
    if not rows:
        return pd.DataFrame()

    registros: list[dict[str, Any]] = []
    for row in rows:
        item = {k: v for k, v in row.items() if k != "apas"}
        apas_data = row.get("apas")
        if isinstance(apas_data, dict):
            for chave, valor in apas_data.items():
                if chave == "id":
                    item.setdefault("apa_uuid", valor)
                else:
                    item[chave] = valor

        id_num = item.get("id_numero")
        if id_num is not None and not pd.isna(id_num):
            item["Vinculo_APA"] = _formatar_vinculo_apa(id_num)

        if item.get("negociador_principal") is not None:
            neg_limpo = utils.limpar_nome_negociador(item["negociador_principal"])
            item["negociador_principal"] = neg_limpo
            item["NEGOCIADOR PRINCIPAL"] = neg_limpo
            item["Negociador Principal do incidente crítico"] = neg_limpo
        if item.get("tipologia") is not None:
            item["Tipologia do incidente crítico"] = item["tipologia"]
        if item.get("modalidade_incidente") is not None:
            item["Modalidade do incidente crítico"] = item["modalidade_incidente"]

        registros.append(item)

    return pd.DataFrame(registros)


@st.cache_data(ttl=CACHE_TTL)
def fetch_tecnicas_com_apa() -> pd.DataFrame:
    """Técnicas com dados da APA associada (join PostgREST via FK apa_id)."""
    client = get_supabase_client()
    response = (
        client.table(TABELA_TECNICAS)
        .select(SELECT_TECNICAS_COM_APA)
        .execute()
    )
    return _flatten_tecnicas_join(response.data or [])


def buscar_tecnicas_por_apa(apa_ref: Any) -> pd.DataFrame:
    """
    Técnicas vinculadas a uma APA.
    `apa_ref` aceita UUID, id_numero (6), 'APA 006' ou '6'.
    """
    apa_uuid = buscar_apa_uuid(apa_ref)
    if not apa_uuid:
        return pd.DataFrame()

    client = get_supabase_client()
    response = (
        client.table(TABELA_TECNICAS)
        .select(SELECT_TECNICAS_COM_APA)
        .eq("apa_id", apa_uuid)
        .execute()
    )
    return _flatten_tecnicas_join(response.data or [])


def test_connection() -> tuple[bool, int, int, str]:
    """
    Testa a conexão e retorna (ok, total_apas, total_tecnicas, mensagem).
    """
    try:
        client = get_supabase_client()
        apas = client.table(TABELA_APAS).select("id", count="exact").limit(1).execute()
        tecs = client.table(TABELA_TECNICAS).select("id", count="exact").limit(1).execute()
        n_apas = apas.count if apas.count is not None else len(fetch_apas())
        n_tecs = tecs.count if tecs.count is not None else len(fetch_tecnicas())
        return True, int(n_apas), int(n_tecs), "Conexão Supabase OK"
    except Exception as exc:
        return False, 0, 0, str(exc)


def _expandir_funcoes_dados(row: pd.Series, destino: dict[str, Any]) -> None:
    bruto = row.get("funcoes_dados")
    if bruto is None or (isinstance(bruto, float) and pd.isna(bruto)):
        return
    if isinstance(bruto, str):
        try:
            bruto = json.loads(bruto)
        except json.JSONDecodeError:
            return
    if isinstance(bruto, dict):
        for chave, valor in bruto.items():
            chave_str = str(chave)
            if chave_str == "__status_apontamento__" and valor:
                destino.setdefault("Status_APA", str(valor).strip())
                continue
            if chave_str == "__apontamentos_dados__" and valor is not None:
                destino.setdefault("Apontamentos_Dados", valor)
                continue
            if valor is not None and str(valor).strip():
                destino[chave_str] = valor


def apas_para_formato_app(df: pd.DataFrame) -> pd.DataFrame:
    """Converte APAs do Supabase para o formato legado consumido pelo app."""
    if df.empty:
        return pd.DataFrame()

    registros: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        item: dict[str, Any] = {}

        record_id = row.get("id")
        if record_id is not None and not pd.isna(record_id):
            rec_str = str(record_id)
            item["Airtable_Record_ID"] = rec_str
            item["record_id_airtable"] = rec_str

        id_num = row.get("id_numero")
        if id_num is not None and not pd.isna(id_num):
            item["ID"] = f"APA {int(id_num):03d}"

        for col_db, col_legacy in MAPA_APA_PARA_LEGADO.items():
            if col_db == "id_numero":
                continue
            if col_db in row.index and not pd.isna(row[col_db]):
                val_col = row[col_db]
                if col_db in COLUNAS_NEGOCIADORES_DB:
                    val_limpo = utils.limpar_nome_negociador(val_col)
                    if val_limpo and val_limpo != "N/D":
                        val_col = val_limpo
                item[col_legacy] = val_col

        _expandir_funcoes_dados(row, item)

        if "status_apontamento" in row.index and not pd.isna(row["status_apontamento"]):
            val_status = str(row["status_apontamento"]).strip()
            if val_status:
                item["Status_APA"] = val_status
        item.setdefault("Status_APA", "finalizada")

        if "apontamentos_dados" in row.index and row["apontamentos_dados"] is not None:
            val_ap = row["apontamentos_dados"]
            if not (isinstance(val_ap, float) and pd.isna(val_ap)):
                item["Apontamentos_Dados"] = val_ap

        registros.append(item)

    return pd.DataFrame(registros)


def tecnicas_para_formato_app(df: pd.DataFrame | None = None) -> pd.DataFrame:
    """Converte técnicas (com join APA) para o formato legado consumido pelo app."""
    if df is None:
        df = fetch_tecnicas_com_apa()
    if df.empty:
        return pd.DataFrame()

    registros: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        item: dict[str, Any] = {}

        record_id = row.get("id")
        if record_id is not None and not pd.isna(record_id):
            item["Airtable_Record_ID"] = str(record_id)

        if "tecnica" in row.index and not pd.isna(row["tecnica"]):
            item["TÉCNICAS"] = row["tecnica"]
        if "trecho_transcricao" in row.index and not pd.isna(row["trecho_transcricao"]):
            item["TRECHO DA TRANSCRIÇÃO"] = row["trecho_transcricao"]
        if "atitude_causador" in row.index and not pd.isna(row["atitude_causador"]):
            item["ATITUDE DO CAUSADOR"] = row["atitude_causador"]

        vinculo = row.get("Vinculo_APA", row.get("id_numero"))
        if vinculo is not None and not pd.isna(vinculo):
            if isinstance(vinculo, str) and vinculo.strip().upper().startswith("APA"):
                item["Vinculo_APA"] = vinculo.strip()
            else:
                item["Vinculo_APA"] = _formatar_vinculo_apa(vinculo)

        apa_uuid = row.get("apa_id")
        if apa_uuid is not None and not pd.isna(apa_uuid):
            item["apa_id"] = str(apa_uuid)

        for col in (
            "NEGOCIADOR PRINCIPAL",
            "Negociador Principal do incidente crítico",
            "Tipologia do incidente crítico",
            "Modalidade do incidente crítico",
        ):
            if col in row.index and not pd.isna(row[col]):
                item[col] = row[col]

        registros.append(item)

    return pd.DataFrame(registros)


def buscar_dados_apa() -> tuple[pd.DataFrame, str]:
    """Compatível com airtable_link.buscar_dados_apa()."""
    try:
        df = apas_para_formato_app(fetch_apas())
        if df.empty:
            return df, "Nenhuma APA encontrada no Supabase"
        return df, f"{len(df)} APAs carregadas (Supabase)"
    except Exception as exc:
        return pd.DataFrame(), f"Erro ao carregar APAs do Supabase: {exc}"


def buscar_todas_tecnicas() -> tuple[pd.DataFrame, str]:
    """Compatível com airtable_link.buscar_todas_tecnicas()."""
    try:
        df_join = fetch_tecnicas_com_apa()
        df = tecnicas_para_formato_app(df_join)
        if df.empty:
            return df, "Nenhuma técnica encontrada no Supabase"
        return df, f"{len(df)} técnicas carregadas (Supabase)"
    except Exception as exc:
        limpar_cache()
        st.cache_data.clear()
        return pd.DataFrame(), f"Erro ao carregar técnicas do Supabase: {exc}"


# ============================================================
# Escrita (insert / update / delete)
# ============================================================

def _vazio(val: Any) -> bool:
    if val is None:
        return True
    try:
        if pd.isna(val):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(val, str) and not val.strip()


def _normalizar_id_numero(val: Any) -> int | None:
    if _vazio(val):
        return None
    s = str(val).strip()
    if s.upper().startswith("APA"):
        s = s.upper().replace("APA", "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None


def _proximo_id_numero(client: Client) -> int:
    resp = (
        client.table(TABELA_APAS)
        .select("id_numero")
        .order("id_numero", desc=True)
        .limit(1)
        .execute()
    )
    if resp.data:
        return int(resp.data[0]["id_numero"]) + 1
    return 1


def buscar_apa_uuid(id_apa: Any) -> str | None:
    """Resolve UUID da APA a partir de id_numero, 'APA 031' ou UUID."""
    if _vazio(id_apa):
        return None

    bruto = str(id_apa).strip()
    if len(bruto) == 36 and bruto.count("-") == 4:
        return bruto

    id_num = _normalizar_id_numero(bruto)
    if id_num is None:
        return None

    client = get_supabase_client()
    resp = (
        client.table(TABELA_APAS)
        .select("id")
        .eq("id_numero", id_num)
        .limit(1)
        .execute()
    )
    if resp.data:
        return str(resp.data[0]["id"])
    return None


def _preparar_payload_apa(
    dados_apa: dict[str, Any],
    apa_id: str | None = None,
) -> dict[str, Any]:
    """Converte payload legado (formulário) para colunas snake_case do Supabase."""
    bruto = dict(dados_apa)
    bruto.pop("ID", None)
    bruto.pop("id", None)

    try:
        utils.validar_tempos_payload_airtable(bruto)
    except ValueError:
        raise

    payload: dict[str, Any] = {}
    funcoes: dict[str, str] = {}

    for chave, valor in bruto.items():
        if _vazio(valor):
            continue

        if str(chave).startswith(PREFIXO_FUNCOES):
            funcoes[str(chave)] = str(valor).strip()
            continue

        if chave in MAPA_LEGADO_PARA_APA:
            col_db = MAPA_LEGADO_PARA_APA[chave]
        elif chave in MAPA_APA_PARA_LEGADO:
            col_db = chave
        else:
            continue

        if col_db == "id_numero":
            payload[col_db] = _normalizar_id_numero(valor)
        elif col_db == "data_ocorrencia":
            s = str(valor).strip()
            payload[col_db] = s[:10] if len(s) >= 10 else s
        elif col_db in COLUNAS_NEGOCIADORES_DB:
            limpo = utils.limpar_nome_negociador(valor)
            payload[col_db] = limpo if limpo != "N/D" else str(valor).strip()
        else:
            payload[col_db] = valor

    if funcoes:
        if apa_id:
            client = get_supabase_client()
            atual = (
                client.table(TABELA_APAS)
                .select("funcoes_dados")
                .eq("id", apa_id)
                .limit(1)
                .execute()
            )
            existente: dict[str, Any] = {}
            if atual.data:
                bruto_func = atual.data[0].get("funcoes_dados")
                if isinstance(bruto_func, dict):
                    existente = bruto_func
                elif isinstance(bruto_func, str):
                    try:
                        existente = json.loads(bruto_func)
                    except json.JSONDecodeError:
                        existente = {}
            existente.update(funcoes)
            payload["funcoes_dados"] = existente
        else:
            payload["funcoes_dados"] = funcoes

    return payload


def _formatar_id_apa(id_numero: Any) -> str | None:
    if id_numero is None or _vazio(id_numero):
        return None
    return f"APA {int(id_numero):03d}"


def _erro_coluna_inexistente(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "pgrst204" in msg
        or "42703" in msg
        or "column" in msg and ("does not exist" in msg or "could not find" in msg)
    )


def _ler_funcoes_dados_atuais(client: Client, apa_id: str) -> dict[str, Any]:
    atual = (
        client.table(TABELA_APAS)
        .select("funcoes_dados")
        .eq("id", apa_id)
        .limit(1)
        .execute()
    )
    if not atual.data:
        return {}
    bruto_func = atual.data[0].get("funcoes_dados")
    if isinstance(bruto_func, dict):
        return dict(bruto_func)
    if isinstance(bruto_func, str):
        try:
            parsed = json.loads(bruto_func)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def salvar_apontamentos_apa(
    apa_id: Any,
    status_apontamento: str | None = None,
    apontamentos_dados: dict[str, Any] | None = None,
) -> tuple[bool, str | None]:
    """
    Salva status ('finalizada' | 'pendente') e apontamentos_dados (7 fases + diffs).
    Usa colunas dedicadas (`status_apontamento`, `apontamentos_dados`) se existirem no
    Supabase; caso contrário, faz fallback automático dentro de `funcoes_dados` JSONB.
    """
    apa_uuid = buscar_apa_uuid(apa_id)
    if not apa_uuid:
        return False, f"APA {apa_id!r} não encontrada no Supabase."

    payload: dict[str, Any] = {}
    if status_apontamento is not None:
        payload["status_apontamento"] = str(status_apontamento).strip()
    if apontamentos_dados is not None:
        payload["apontamentos_dados"] = apontamentos_dados

    if not payload:
        return False, "Nenhum dado de apontamento para salvar."

    try:
        client = get_supabase_client()
        try:
            client.table(TABELA_APAS).update(payload).eq("id", apa_uuid).execute()
        except Exception as exc_col:
            if not _erro_coluna_inexistente(exc_col):
                raise
            funcoes_atual = _ler_funcoes_dados_atuais(client, apa_uuid)
            if status_apontamento is not None:
                funcoes_atual["__status_apontamento__"] = str(status_apontamento).strip()
            if apontamentos_dados is not None:
                funcoes_atual["__apontamentos_dados__"] = apontamentos_dados
            client.table(TABELA_APAS).update({"funcoes_dados": funcoes_atual}).eq("id", apa_uuid).execute()

        invalidar_cache_completo()
        return True, None
    except Exception as exc:
        return False, str(exc)


def salvar_apa(dados_apa: dict[str, Any], apa_id: str | None = None) -> dict[str, Any]:
    """
    Insere ou atualiza uma APA na tabela `apas`.

    Retorno compatível com airtable_link.criar_nova_apa():
      {"id": "APA 031", "record_id": "<uuid>", "erro": None}
    """
    try:
        client = get_supabase_client()
        status_extra = dados_apa.get("Status_APA")
        apontamentos_extra = dados_apa.get("Apontamentos_Dados")
        payload = _preparar_payload_apa(dados_apa, apa_id=apa_id)

        if not payload and status_extra is None and apontamentos_extra is None:
            return {"id": None, "record_id": apa_id, "erro": "Nenhum dado para salvar."}

        if apa_id:
            resp = client.table(TABELA_APAS).update(payload).eq("id", apa_id).execute() if payload else None
            uuid = apa_id
            id_fmt = _formatar_id_apa(resp.data[0].get("id_numero")) if (resp and resp.data) else None
        else:
            if "id_numero" not in payload:
                payload["id_numero"] = _proximo_id_numero(client)
            resp = client.table(TABELA_APAS).insert(payload).execute()
            if not resp.data:
                return {"id": None, "record_id": apa_id, "erro": "Supabase não retornou dados."}
            row = resp.data[0]
            uuid = str(row["id"])
            id_fmt = _formatar_id_apa(row.get("id_numero"))

        if status_extra is not None or apontamentos_extra is not None:
            ok_ap, err_ap = salvar_apontamentos_apa(
                uuid,
                status_apontamento=status_extra,
                apontamentos_dados=apontamentos_extra,
            )
            if not ok_ap:
                return {"id": id_fmt, "record_id": uuid, "erro": err_ap}
        else:
            invalidar_cache_completo()

        return {"id": id_fmt, "record_id": uuid, "erro": None}

    except ValueError as exc:
        return {"id": None, "record_id": apa_id, "erro": str(exc)}
    except Exception as exc:
        return {"id": None, "record_id": apa_id, "erro": str(exc)}


def _preparar_payload_tecnica(item: dict[str, Any], apa_id: str) -> dict[str, Any]:
    tecnica = item.get("tecnica") or item.get("TÉCNICAS")
    trecho = item.get("trecho_transcricao") or item.get("TRECHO DA TRANSCRIÇÃO")
    atitude = item.get("atitude_causador", item.get("ATITUDE DO CAUSADOR"))

    if _vazio(tecnica) or utils.tecnica_eh_placeholder(tecnica):
        raise ValueError("Campo TÉCNICAS/tecnica obrigatório ou placeholder inválido.")
    tecnica_norm = utils.normalizar_nome_tecnica(tecnica)
    if not tecnica_norm:
        raise ValueError("Campo TÉCNICAS/tecnica inválido após normalização.")
    if _vazio(trecho):
        trecho = "(trecho nao informado)"

    payload: dict[str, Any] = {
        "apa_id": apa_id,
        "tecnica": tecnica_norm,
        "trecho_transcricao": str(trecho).strip(),
    }

    if not _vazio(atitude):
        if isinstance(atitude, str) and "," in atitude:
            atitude = atitude.split(",", 1)[0].strip()
        try:
            n = int(atitude)
            if n in (-1, 0, 1):
                payload["atitude_causador"] = n
        except (ValueError, TypeError):
            pass

    return payload


def salvar_tecnicas(
    apa_id: Any,
    lista_tecnicas: list[dict[str, Any]],
) -> tuple[int, int, list[str]]:
    """
    Insere ou atualiza técnicas vinculadas à APA.

    `apa_id` deve ser o UUID da APA; também aceita id_numero ou 'APA 031'
    (resolvido via buscar_apa_uuid antes de gravar).
    Item com `id` ou `Airtable_Record_ID` faz update; caso contrário, insert.
    Retorna (inseridas, atualizadas, erros).
    """
    apa_uuid = buscar_apa_uuid(apa_id)
    if not apa_uuid:
        return 0, 0, [f"APA {apa_id!r} não encontrada. apa_id deve ser UUID ou id_numero."]

    client = get_supabase_client()
    inseridas = 0
    atualizadas = 0
    erros: list[str] = []

    for idx, item in enumerate(lista_tecnicas):
        try:
            payload = _preparar_payload_tecnica(item, apa_uuid)
            reg_id = item.get("id") or item.get("Airtable_Record_ID") or item.get("record_id")

            if reg_id and not _vazio(reg_id):
                client.table(TABELA_TECNICAS).update(
                    {k: v for k, v in payload.items() if k != "apa_id"}
                ).eq("id", str(reg_id)).execute()
                atualizadas += 1
            else:
                client.table(TABELA_TECNICAS).insert(payload).execute()
                inseridas += 1
        except Exception as exc:
            nome = item.get("TÉCNICAS") or item.get("tecnica") or f"linha {idx + 1}"
            erros.append(f"{nome}: {exc}")

    if inseridas or atualizadas:
        invalidar_cache_completo()

    return inseridas, atualizadas, erros


def criar_tecnica(
    payload: dict[str, Any],
    apa_id: str | None = None,
    vinculo_record_id: str | None = None,
    id_apa: Any = None,
) -> tuple[bool, str | None]:
    """Compatível com airtable_link.criar_tecnica()."""
    uuid = apa_id or vinculo_record_id or buscar_apa_uuid(id_apa)
    if not uuid:
        return False, f"Não foi possível localizar a APA {id_apa or 'informada'}."

    ins, upd, erros = salvar_tecnicas(uuid, [payload])
    if erros:
        return False, erros[0]
    if ins + upd == 0:
        return False, "Nenhuma técnica gravada."
    return True, None


def atualizar_apa_validacao(
    id_apa: Any,
    payload: dict[str, Any],
    record_id_interno: str | None = None,
) -> bool:
    """Compatível com airtable_link.atualizar_apa_validacao()."""
    apa_uuid = record_id_interno or buscar_apa_uuid(id_apa)
    if not apa_uuid:
        raise ValueError(f"APA {id_apa} não encontrada no Supabase.")

    resultado = salvar_apa(payload, apa_id=apa_uuid)
    if resultado.get("erro"):
        raise RuntimeError(resultado["erro"])
    return True


def criar_nova_apa(payload: dict[str, Any]) -> dict[str, Any]:
    """Compatível com airtable_link.criar_nova_apa()."""
    return salvar_apa(payload)


def deletar_tecnicas_por_apa(apa_id: Any) -> tuple[int, str | None]:
    """
    Remove todas as técnicas vinculadas à APA (para reenvio sem duplicar).
    Aceita UUID, id_numero ou 'APA 031'. Retorna (removidas, erro).
    """
    apa_uuid = buscar_apa_uuid(apa_id)
    if not apa_uuid:
        return 0, f"APA {apa_id!r} não encontrada."

    try:
        client = get_supabase_client()
        existentes = (
            client.table(TABELA_TECNICAS)
            .select("id")
            .eq("apa_id", apa_uuid)
            .execute()
        )
        n = len(existentes.data or [])
        if n:
            client.table(TABELA_TECNICAS).delete().eq("apa_id", apa_uuid).execute()
            invalidar_cache_completo()
        return n, None
    except Exception as exc:
        return 0, str(exc)


def limpar_e_normalizar_tecnicas() -> dict[str, Any]:
    """
    Limpeza em massa:
    1) remove placeholders 'Escolher um item.'
    2) renomeia técnicas para a forma canônica (espaços/plural/caixa)
    """
    client = get_supabase_client()
    resp = client.table(TABELA_TECNICAS).select("id,tecnica").execute()
    rows = resp.data or []

    removidos = 0
    atualizados = 0
    inalterados = 0
    erros: list[str] = []

    for row in rows:
        reg_id = row.get("id")
        nome = row.get("tecnica")
        try:
            if utils.tecnica_eh_placeholder(nome):
                client.table(TABELA_TECNICAS).delete().eq("id", reg_id).execute()
                removidos += 1
                continue

            canonico = utils.normalizar_nome_tecnica(nome)
            atual = str(nome or "").strip()
            if not canonico:
                client.table(TABELA_TECNICAS).delete().eq("id", reg_id).execute()
                removidos += 1
                continue
            if canonico != atual:
                client.table(TABELA_TECNICAS).update({"tecnica": canonico}).eq("id", reg_id).execute()
                atualizados += 1
            else:
                inalterados += 1
        except Exception as exc:
            erros.append(f"{reg_id}: {exc}")

    if removidos or atualizados:
        invalidar_cache_completo()

    return {
        "total": len(rows),
        "removidos": removidos,
        "atualizados": atualizados,
        "inalterados": inalterados,
        "erros": erros,
    }


def limpar_postos_negociadores_apas(dry_run: bool = True) -> dict[str, Any]:
    """
    Remove posto/graduação (Cap PM, Sgt PM, Cb PM, Sd PM, etc.) das colunas de
    negociadores na tabela `apas` do Supabase, mantendo apenas os nomes.

    Use dry_run=True para visualizar as alterações antes de aplicar no banco.
    """
    client = get_supabase_client()
    cols = "id,id_numero," + ",".join(COLUNAS_NEGOCIADORES_DB)
    resp = client.table(TABELA_APAS).select(cols).execute()
    rows = resp.data or []

    atualizadas = 0
    inalteradas = 0
    alteracoes: list[dict[str, Any]] = []
    erros: list[str] = []

    for row in rows:
        reg_id = row.get("id")
        id_num = row.get("id_numero")
        updates: dict[str, str] = {}
        diff_row: dict[str, tuple[str, str]] = {}

        for col in COLUNAS_NEGOCIADORES_DB:
            bruto = row.get(col)
            if bruto is None or _vazio(bruto):
                continue
            atual_str = str(bruto).strip()
            limpo = utils.limpar_nome_negociador(atual_str)
            if limpo and limpo != "N/D" and limpo != atual_str:
                updates[col] = limpo
                diff_row[col] = (atual_str, limpo)

        if not updates:
            inalteradas += 1
            continue

        alteracoes.append({
            "id": reg_id,
            "apa": _formatar_id_apa(id_num) or reg_id,
            "campos": diff_row,
        })

        if not dry_run:
            try:
                client.table(TABELA_APAS).update(updates).eq("id", reg_id).execute()
                atualizadas += 1
            except Exception as exc:
                erros.append(f"{reg_id}: {exc}")

    if not dry_run and atualizadas:
        invalidar_cache_completo()

    return {
        "dry_run": dry_run,
        "total": len(rows),
        "com_alteracao": len(alteracoes),
        "atualizadas": atualizadas,
        "inalteradas": inalteradas,
        "alteracoes": alteracoes,
        "erros": erros,
    }


def deletar_apa(apa_id: Any) -> tuple[bool, str | None]:
    """Remove APA e técnicas vinculadas. Aceita UUID ou id_numero."""
    apa_uuid = buscar_apa_uuid(apa_id)
    if not apa_uuid:
        return False, f"APA {apa_id!r} não encontrada."

    try:
        client = get_supabase_client()
        client.table(TABELA_TECNICAS).delete().eq("apa_id", apa_uuid).execute()
        client.table(TABELA_APAS).delete().eq("id", apa_uuid).execute()
        invalidar_cache_completo()
        return True, None
    except Exception as exc:
        return False, str(exc)
