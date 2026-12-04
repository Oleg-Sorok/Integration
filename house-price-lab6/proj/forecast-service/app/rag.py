import json
import os
import re

import httpx
from fastapi import HTTPException
from prometheus_client import Counter, Histogram

KB_URL = os.getenv("KB_URL", "http://kb-api:8003").rstrip("/")
OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434").rstrip("/")
GENERATOR_MODEL = os.getenv("GENERATOR_MODEL", "qwen2.5:3b")
RAG_TIMEOUT = float(os.getenv("RAG_TIMEOUT", "240"))

REFUSAL = "У наданих фрагментах недостатньо інформації для пояснення."

EXPLANATIONS = Counter(
    "rag_explanation_total", "RAG explanation requests", ["status"]
)
EXPLANATION_LATENCY = Histogram(
    "rag_explanation_seconds", "RAG explanation generation latency"
)


def valid_citations(answer: str, passage_count: int) -> bool:
    """Accept the explicit refusal or an answer containing only valid [n] citations."""
    if not answer or not answer.strip():
        return False
    if answer.strip() == REFUSAL:
        return True
    markers = re.findall(r"\[([^\[\]]+)\]", answer)
    return bool(markers) and all(
        re.fullmatch(r"\d+", marker) is not None
        and 1 <= int(marker) <= passage_count
        for marker in markers
    )


def make_messages(features: dict, price: float, passages: list[dict]) -> list[dict]:
    context = "\n".join(
        f'[{index}] ({item["source"]}, {item["section"]}) {item["content"]}'
        for index, item in enumerate(passages, start=1)
    )

    system_message = (
        "Ти пояснюєш довідковий контекст оцінки житлової нерухомості. "
        "Використовуй лише надані фрагменти та характеристики об'єкта. "
        "Став посилання [1], [2] тощо на твердження, які спираються на контекст. "
        "Не вигадуй фактів і не роби висновків про район за кодом зонування. "
        "Не стверджуй, що пояснення є точним причинним розкладом ціни. "
        "Якщо передано хоча б один фрагмент, що описує характеристику об'єкта, "
        "надай коротке довідкове пояснення. Не вимагай доказу причинного впливу "
        "ознаки на прогнозовану ціну. Не повертай повідомлення про недостатність "
        "контексту, якщо є релевантні фрагменти."
    )

    user_message = (
        f"Фрагменти бази знань:\n{context}\n\n"
        f"Характеристики об'єкта: {json.dumps(features, ensure_ascii=False)}\n"
        f"Прогнозована ціна: {price:.2f} USD.\n"
        "Сформулюй українською 2–3 короткі конкретні речення "
        "про характеристики цього об'єкта та їхній довідковий контекст. "
        "Використовуй лише факти з наданих фрагментів. "
        "Не вигадуй числовий внесок ознак у ціну. "
        "Кожне твердження з бази знань заверши правильною цитатою [n]."
    )

    return [
        {"role": "system", "content": system_message},
        {"role": "user", "content": user_message},
    ]

def explain(features: dict, predicted_price: float, model_version: str) -> dict:
    query = (
        "Explain this property's valuation context using these Ames Housing fields: "
        "above-ground living area GrLivArea {gr_liv_area}; basement area TotalBsmtSF "
        "{total_bsmt_sf}; garage area GarageArea {garage_area}; construction year "
        "YearBuilt {year_built}; material and finish quality OverallQual {overall_qual}; "
        "zoning category MSZoning {ms_zoning}. Do not infer neighborhood."
    ).format(**features)

    with EXPLANATION_LATENCY.time():
        try:
            with httpx.Client(timeout=RAG_TIMEOUT) as client:
                search_response = client.post(
                    f"{KB_URL}/search",
                    json={"query": query, "k": 5},
                )
                search_response.raise_for_status()
                passages = [
                    item
                    for item in search_response.json().get("passages", [])
                    if item.get("section") != "MSZoning"
                ]

                if not passages:
                    answer = REFUSAL
                else:
                    prompt_features = {
                        key: value for key, value in features.items()
                        if key != "ms_zoning"
                    }
                    messages = make_messages(prompt_features, predicted_price, passages)
                    answer = ""
                    for attempt in range(2):
                        generation_response = client.post(
                            f"{OLLAMA_URL}/v1/chat/completions",
                            json={
                                "model": GENERATOR_MODEL,
                                "messages": messages,
                                "temperature": 0.1,
                                "max_tokens": 220,
                                "stream": False,
                            },
                        )
                        generation_response.raise_for_status()
                        answer = generation_response.json()["choices"][0]["message"]["content"].strip()
                        if valid_citations(answer, len(passages)):
                            break
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "Перепиши відповідь. Дозволені лише окремі номери "
                                    "цитат у форматі [1], [2] тощо, причому номер має "
                                    "відповідати одному з наданих фрагментів. Якщо даних "
                                    f"недостатньо, поверни рівно: {REFUSAL}"
                                ),
                            }
                        )
                    if not valid_citations(answer, len(passages)):
                        raise HTTPException(
                            status_code=502,
                            detail="Generator returned missing or invalid citations",
                        )

            sources = [
                {"citation": index, **passage}
                for index, passage in enumerate(passages, start=1)
            ]
            status = "insufficient_context" if answer == REFUSAL else "ok"
            EXPLANATIONS.labels(status=status).inc()
            return {
                "predicted_price": round(float(predicted_price), 2),
                "currency": "USD",
                "model_version": str(model_version),
                "generator_model": GENERATOR_MODEL,
                "retrieval": "vector",
                "status": status,
                "explanation": answer,
                "sources": sources,
            }
        except HTTPException:
            EXPLANATIONS.labels(status="error").inc()
            raise
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
            EXPLANATIONS.labels(status="error").inc()
            raise HTTPException(
                status_code=503,
                detail="Knowledge base or local language model is unavailable",
            ) from exc
