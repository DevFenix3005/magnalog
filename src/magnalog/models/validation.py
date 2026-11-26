"""Present configuration validation errors in the application language."""

from pydantic import ValidationError


def validation_message(error: Exception) -> str:
    if not isinstance(error, ValidationError):
        return str(error)

    detail = error.errors(include_input=False, include_url=False)[0]
    context = detail.get("ctx", {})
    reason = context.get("error")
    if isinstance(reason, ValueError):
        return str(reason)
    if detail["type"] == "json_invalid":
        return "El archivo de perfiles no contiene JSON válido."

    field = ".".join(str(part) for part in detail["loc"])
    if field:
        if detail["type"] == "missing":
            return f"Falta el campo «{field}»."
        if detail["type"] == "string_type":
            return f"El campo «{field}» debe contener texto."
        return f"Revisa el valor del campo «{field}»."
    return "La configuración no tiene el formato esperado."
