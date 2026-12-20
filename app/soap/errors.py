class SoapError(Exception):
    """Базовый класс ошибок SOAP-клиента."""


class RetryableError(SoapError):
    """Сетевая ошибка, таймаут, 5xx — запрос можно повторить."""


class PermanentError(SoapError):
    """SOAP Fault, 4xx, битый ответ — повторять бессмысленно."""
