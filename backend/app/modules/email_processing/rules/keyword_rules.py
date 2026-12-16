from pydantic import BaseModel, Field, field_validator

from app.modules.email_processing.schemas import EmailField


class KeywordRule(BaseModel):
    """Assign `label` when at least `min_matches` distinct keywords appear in `fields`.

    Matching ignores case and accents and works on whole words ("pago" does not
    match "pagoda"). A keyword may be several words ("código de verificación").
    """

    label: str
    keywords: list[str] = Field(min_length=1)
    fields: list[EmailField] = [EmailField.SUBJECT, EmailField.BODY]
    min_matches: int = Field(default=1, ge=1)

    @field_validator("keywords")
    @classmethod
    def _strip_keywords(cls, keywords: list[str]) -> list[str]:
        cleaned = [kw.strip() for kw in keywords if kw.strip()]
        if not cleaned:
            raise ValueError("at least one non-empty keyword is required")
        return cleaned


# Starting set; adjust or load from DB/config when needed.
DEFAULT_KEYWORD_RULES: list[KeywordRule] = [
    KeywordRule(
        label="invoice",
        keywords=[
            "factura",
            "invoice",
            "recibo",
            "receipt",
            "pago",
            "payment",
            "cobro",
        ],
    ),
    KeywordRule(
        label="security",
        keywords=[
            "contraseña",
            "password",
            "código de verificación",
            "verification code",
            "inicio de sesión",
            "security alert",
            "alerta de seguridad",
        ],
    ),
    KeywordRule(
        label="meeting",
        keywords=[
            "reunión",
            "meeting",
            "convocatoria",
            "invitación",
            "invitation",
            "cita",
        ],
    ),
    KeywordRule(
        label="shipping",
        keywords=[
            "envío",
            "pedido",
            "shipment",
            "tracking",
            "seguimiento",
            "entrega",
            "delivery",
        ],
    ),
]
