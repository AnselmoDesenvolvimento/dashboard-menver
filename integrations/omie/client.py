import logging
import os
from typing import Any

import requests
from dotenv import load_dotenv


load_dotenv()

logger = logging.getLogger(__name__)

OMIE_BASE_URL = os.environ.get("OMIE_BASE_URL", "https://app.omie.com.br/api/v1")
OMIE_APP_KEY = os.environ.get("OMIE_APP_KEY", "")
OMIE_APP_SECRET = os.environ.get("OMIE_APP_SECRET", "")
OMIE_API_TIMEOUT = int(os.environ.get("OMIE_API_TIMEOUT", "60"))


class OmieClientError(RuntimeError):
    """Raised when Omie returns an error or an invalid response."""


def post_omie(endpoint: str, call: str, param: dict[str, Any]) -> dict[str, Any]:
    if not OMIE_APP_KEY or not OMIE_APP_SECRET:
        raise OmieClientError("OMIE_APP_KEY e OMIE_APP_SECRET precisam estar definidos no ambiente.")

    url = f"{OMIE_BASE_URL.rstrip('/')}/{endpoint.strip('/')}/"
    payload = {
        "call": call,
        "app_key": OMIE_APP_KEY,
        "app_secret": OMIE_APP_SECRET,
        "param": [param],
    }

    try:
        logger.info("Chamando Omie endpoint=%s call=%s", endpoint, call)
        response = requests.post(url, json=payload, timeout=OMIE_API_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.Timeout as exc:
        logger.error("Timeout ao chamar Omie endpoint=%s call=%s", endpoint, call)
        raise OmieClientError(f"Timeout ao chamar Omie ({endpoint}/{call}).") from exc
    except requests.RequestException as exc:
        logger.error("Erro HTTP ao chamar Omie endpoint=%s call=%s: %s", endpoint, call, exc)
        raise OmieClientError(f"Erro HTTP ao chamar Omie ({endpoint}/{call}): {exc}") from exc
    except ValueError as exc:
        logger.error("Resposta JSON inválida do Omie endpoint=%s call=%s", endpoint, call)
        raise OmieClientError(f"Resposta JSON inválida do Omie ({endpoint}/{call}).") from exc

    if isinstance(data, dict) and data.get("faultstring"):
        logger.error("Erro de negócio do Omie endpoint=%s call=%s: %s", endpoint, call, data["faultstring"])
        raise OmieClientError(f"Erro retornado pelo Omie: {data['faultstring']}")

    if not isinstance(data, dict):
        raise OmieClientError(f"Resposta inesperada do Omie ({endpoint}/{call}).")

    return data
