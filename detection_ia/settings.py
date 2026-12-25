"""Paramètres du plugin (QgsSettings) et clés API chiffrées (base d'authentification QGIS).

Chaque fournisseur a sa propre clé, stockée dans une configuration d'authentification
QGIS (chiffrée par le mot de passe principal). Seul l'identifiant de la configuration
est conservé dans les paramètres. Si la base d'authentification est indisponible, la
clé est conservée en mémoire pour la session uniquement.
"""

from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsSettings

from .i18n import N_, tr

PREFIX = "detection_ia/"
AUTH_NAME = N_("Détection IA – clé {label}")

_SESSION_KEYS = {}


def get(key, default=None, kind=None):
    value = QgsSettings().value(PREFIX + key, default)
    if kind is bool:
        return value in (True, "true", "True", 1, "1")
    if kind is not None:
        try:
            return kind(value)
        except (TypeError, ValueError):
            return default
    return value


def set_value(key, value):
    QgsSettings().setValue(PREFIX + key, value)


def _manager():
    manager = QgsApplication.authManager()
    if manager is None or manager.isDisabled():
        return None
    return manager


def load_api_key(provider):
    if provider in _SESSION_KEYS:
        return _SESSION_KEYS[provider]
    authcfg = get(f"authcfg/{provider}", "")
    manager = _manager()
    if not authcfg or manager is None or authcfg not in list(manager.configIds()):
        return ""
    config = QgsAuthMethodConfig()
    result = manager.loadAuthenticationConfig(authcfg, config, True)
    if isinstance(result, tuple):
        ok, config = result[0], result[-1]
    else:
        ok = result
    return str(config.config("password", "") or "").strip() if ok else ""


def has_api_key(provider):
    if _SESSION_KEYS.get(provider):
        return True
    authcfg = get(f"authcfg/{provider}", "")
    manager = _manager()
    return bool(authcfg and manager is not None and authcfg in list(manager.configIds()))


def save_api_key(provider, label, key):
    """Enregistrer (ou effacer si vide) la clé. Renvoie True si elle est chiffrée."""
    key = (key or "").strip()
    manager = _manager()
    authcfg = get(f"authcfg/{provider}", "")
    exists = bool(authcfg and manager is not None and authcfg in list(manager.configIds()))
    if not key:
        _SESSION_KEYS.pop(provider, None)
        if exists:
            manager.removeAuthenticationConfig(authcfg)
        set_value(f"authcfg/{provider}", "")
        return True
    if manager is not None:
        config = QgsAuthMethodConfig("Basic")
        config.setName(tr(AUTH_NAME).format(label=label))
        config.setConfig("username", "api_key")
        config.setConfig("password", key)
        if exists:
            config.setId(authcfg)
            ok = manager.updateAuthenticationConfig(config)
        else:
            ok = manager.storeAuthenticationConfig(config)
        if isinstance(ok, tuple):
            ok, config = ok[0], ok[-1]
        if ok and config.id():
            set_value(f"authcfg/{provider}", config.id())
            _SESSION_KEYS.pop(provider, None)
            return True
    _SESSION_KEYS[provider] = key
    return False


def qgis_proxy_url():
    """Proxy HTTP configuré dans QGIS (Préférences › Réseau), au format URL, ou ""."""
    try:
        from qgis.core import QgsNetworkAccessManager
        from qgis.PyQt.QtNetwork import QNetworkProxy
        from urllib.parse import quote
        proxy = QgsNetworkAccessManager.instance().fallbackProxy()
        http_types = []
        for name in ("HttpProxy", "HttpCachingProxy"):
            scoped = getattr(getattr(QNetworkProxy, "ProxyType", None), name, None)
            value = scoped if scoped is not None else getattr(QNetworkProxy, name, None)
            if value is not None:
                http_types.append(value)
        if proxy.type() not in http_types or not proxy.hostName():
            return ""
        auth = ""
        if proxy.user():
            password = ":" + quote(proxy.password(), safe="") if proxy.password() else ""
            auth = quote(proxy.user(), safe="") + password + "@"
        return f"http://{auth}{proxy.hostName()}:{proxy.port()}"
    except Exception:  # noqa: BLE001
        return ""
