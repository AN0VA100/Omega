"""
Firma de URLs de Cloudinary al serializar evidencias y comprobantes.
La firma no vuelve privado un archivo subido como `upload`: la URL sin firma sigue siendo válida.
"""
import re
from urllib.parse import unquote, urlsplit

import cloudinary
from cloudinary.utils import cloudinary_url
from django.conf import settings

RUTA = re.compile(
    r'^/(?P<nube>[^/]+)/(?P<recurso>image|video|raw)/(?P<tipo>upload|authenticated|private)/'
    r'(?:v(?P<version>\d+)/)?(?P<publico>.+)$'
)


def generar_url_firmada(url):
    """Devuelve la URL firmada si es de nuestra cuenta de Cloudinary; si no, la original."""
    if not url or not settings.CLOUDINARY_ACTIVO:
        return url
    try:
        partes = urlsplit(url)
    except ValueError:
        return url
    if partes.scheme not in ('http', 'https') or partes.netloc != 'res.cloudinary.com' or partes.query:
        return url
    ruta = RUTA.match(partes.path)
    if not ruta or ruta['nube'] != cloudinary.config().cloud_name or ruta['publico'].startswith('s--'):
        return url
    publico = unquote(ruta['publico'])
    opciones = {
        'resource_type': ruta['recurso'], 'type': ruta['tipo'], 'sign_url': True, 'secure': True,
    }
    if ruta['version']:
        opciones['version'] = ruta['version']
    return cloudinary_url(publico, **opciones)[0]
