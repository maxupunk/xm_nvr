"""Erros do cliente DVRIP."""


class DvripError(Exception):
    """Falha de comunicação ou resposta inválida do NVR."""


class DvripAuthError(DvripError):
    """Login recusado: repetir a tentativa pode bloquear o usuário no NVR."""


class DvripPermissionError(DvripError):
    """O usuário do NVR não tem permissão para a operação."""
