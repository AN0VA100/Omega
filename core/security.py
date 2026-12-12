"""
Defensas transversales de entrada: caracteres de control / Null Bytes y URLs no permitidas.
"""
import ipaddress
import re
from urllib.parse import unquote_plus, urlsplit

from django.http import JsonResponse
from rest_framework.exceptions import ParseError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser

# Se permiten tabulación, salto de línea y retorno de carro.
CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
MENSAJE_CONTROL = 'La solicitud contiene caracteres de control no permitidos.'


def contiene_control(valor) -> bool:
    if isinstance(valor, str):
        return bool(CONTROL.search(valor))
    if hasattr(valor, 'lists'):  # QueryDict
        return any(contiene_control(k) or contiene_control(v) for k, v in valor.lists())
    if isinstance(valor, dict):
        return any(contiene_control(k) or contiene_control(v) for k, v in valor.items())
    if isinstance(valor, (list, tuple)):
        return any(contiene_control(v) for v in valor)
    return False


def _exigir_texto_limpio(data):
    if contiene_control(data):
        raise ParseError(MENSAJE_CONTROL)


class SafeJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        _exigir_texto_limpio(data)
        return data


class SafeFormParser(FormParser):
    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)
        _exigir_texto_limpio(data)
        return data


class SafeMultiPartParser(MultiPartParser):
    def parse(self, stream, media_type=None, parser_context=None):
        resultado = super().parse(stream, media_type, parser_context)
        _exigir_texto_limpio(resultado.data)
        return resultado


class QueryStringSeguraMiddleware:
    """Rechaza con 400 filtros con Null Bytes o caracteres de control (PostgreSQL fallaría con 500)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if CONTROL.search(unquote_plus(request.META.get('QUERY_STRING', ''))):
            return JsonResponse({'detail': MENSAJE_CONTROL}, status=400)
        return self.get_response(request)


def es_url_publica(url: str, host_propio: str | None = None) -> bool:
    """Solo http(s) sin credenciales y hacia un host público (o el propio backend)."""
    if not url or CONTROL.search(url) or '\\' in url or any(c.isspace() for c in url):
        return False
    try:
        partes = urlsplit(url)
        host = (partes.hostname or '').rstrip('.').lower()
        partes.port  # lanza ValueError si el puerto no es numérico
    except ValueError:
        return False
    if partes.scheme not in ('http', 'https') or not host or partes.username or partes.password:
        return False
    if host_propio and partes.netloc.lower() == host_propio.lower():
        return True
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    if '.' not in host or host.endswith(('.localhost', '.local', '.internal')):
        return False
    # Formas numéricas alternativas de una IP (127.1, 0x7f.0.0.1).
    return not all(re.fullmatch(r'0x[0-9a-f]+|[0-9]+', parte) for parte in host.split('.'))
