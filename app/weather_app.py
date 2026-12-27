import hashlib
import ipaddress
import logging
import mimetypes
import os
import time
import urllib.parse
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

import requests
from flask import Flask, g, jsonify, render_template, request
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

if __package__:
    from .api_contracts import (
        DAILY_FIELDS,
        MAX_DAILY_POINTS,
        MAX_SEARCH_RESULTS,
        InvalidUpstreamPayload,
        error_response,
        health_response,
        validate_location_response,
        validate_reverse_location_response,
        validate_search_response,
        validate_weather_response,
        weather_response,
    )
    from .search_ranking import fold, rank_search_results
else:
    from api_contracts import (
        DAILY_FIELDS,
        MAX_DAILY_POINTS,
        MAX_SEARCH_RESULTS,
        InvalidUpstreamPayload,
        error_response,
        health_response,
        validate_location_response,
        validate_reverse_location_response,
        validate_search_response,
        validate_weather_response,
        weather_response,
    )
    from search_ranking import fold, rank_search_results

mimetypes.add_type("font/woff2", ".woff2")


OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# {ip} is replaced with the visitor's public address.
IP_LOCATION_URL = "https://ipapi.co/{ip}/json/"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
REVERSE_GEOCODING_URL = "https://nominatim.openstreetmap.org/reverse"

# Health probes and the dashboard's own CSS, JavaScript and map should not
# use up a visitor's API request budget.
# The page loads only its own CSS, scripts, fonts and map. The data: image
# is the emoji favicon in the template.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)

# IP-based locations change rarely and the provider's free tier is small.
IP_LOCATION_CACHE_TTL = 3600

# Nominatim's usage policy asks for an identifying User-Agent with a contact.
USER_AGENT = "weather-lookup/1.0 (+https://github.com/pistashios1/docker-weather-test)"

# Static files live in public/ so Vercel can serve them from its CDN at /static.
# Flask serves the same folder at the same URL when running locally or in Docker.
PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"
STATIC_DIR = PUBLIC_DIR / "static"

# Vercel sets this header itself, overwriting anything the client sends. It must
# not be trusted anywhere else, where a client could set it.
VERCEL_CLIENT_IP_HEADER = "X-Vercel-Forwarded-For"

RATE_LIMIT_EXEMPT_ENDPOINTS = frozenset({"healthz", "readyz", "static"})
STATIC_CACHE_MAX_AGE = 86400


@dataclass(frozen=True)
class AppConfig:
    open_meteo_url: str = OPEN_METEO_URL
    ip_location_url: str = IP_LOCATION_URL
    geocoding_url: str = GEOCODING_URL
    reverse_geocoding_url: str = REVERSE_GEOCODING_URL
    upstream_timeout: float = 5
    cache_ttl: int = 30
    cache_size: int = 256
    rate_limit: int = 60
    rate_window: int = 60
    search_cache_ttl: int = 300
    trust_vercel_client_ip: bool = False

    @classmethod
    def from_env(cls):
        # os.environ.get() returns str | None, so defaults are strings and parsed
        # in one place. (The old int/float defaults worked at runtime but broke the
        # type signature, and ruff flags them as PLW1508.)
        def positive_int(name: str, default: int) -> int:
            value = int(os.environ.get(name, str(default)))
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero")
            return value

        timeout = float(os.environ.get("UPSTREAM_TIMEOUT", "5"))
        if timeout <= 0:
            raise ValueError("UPSTREAM_TIMEOUT must be greater than zero")
        trust_vercel = os.environ.get("TRUST_VERCEL_CLIENT_IP")
        if trust_vercel is None:
            # Vercel sets VERCEL=1 in every deployment.
            trust_vercel = "true" if os.environ.get("VERCEL") == "1" else "false"
        if trust_vercel.lower() not in {"true", "false"}:
            raise ValueError("TRUST_VERCEL_CLIENT_IP must be true or false")
        return cls(
            open_meteo_url=os.environ.get("OPEN_METEO_URL", OPEN_METEO_URL),
            ip_location_url=os.environ.get("IP_LOCATION_URL", IP_LOCATION_URL),
            geocoding_url=os.environ.get("GEOCODING_URL", GEOCODING_URL),
            reverse_geocoding_url=os.environ.get(
                "REVERSE_GEOCODING_URL", REVERSE_GEOCODING_URL
            ),
            upstream_timeout=timeout,
            cache_ttl=positive_int("WEATHER_CACHE_TTL", 30),
            cache_size=positive_int("WEATHER_CACHE_SIZE", 256),
            rate_limit=positive_int("RATE_LIMIT", 60),
            rate_window=positive_int("RATE_WINDOW", 60),
            search_cache_ttl=positive_int("SEARCH_CACHE_TTL", 300),
            trust_vercel_client_ip=trust_vercel.lower() == "true",
        )


class TTLCache:
    def __init__(self, max_size: int):
        self._items = OrderedDict()
        self._max_size = max_size
        self._lock = Lock()

    def get(self, key: tuple[Any, ...], ttl: int) -> Any:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            created, value = item
            if time.monotonic() - created >= ttl:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return value

    def set(self, key: tuple[Any, ...], value: Any) -> None:
        with self._lock:
            self._items[key] = (time.monotonic(), value)
            self._items.move_to_end(key)
            while len(self._items) > self._max_size:
                self._items.popitem(last=False)


class RateLimiter:
    MAX_CLIENTS = 10_000

    def __init__(self, limit: int, window: int):
        self.limit = limit
        self.window = window
        self._requests = {}
        self._lock = Lock()

    def allowed(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            timestamps = [
                timestamp
                for timestamp in self._requests.get(client, [])
                if now - timestamp < self.window
            ]
            if len(timestamps) >= self.limit:
                self._requests[client] = timestamps
                return False
            timestamps.append(now)
            self._requests[client] = timestamps
            if len(self._requests) > self.MAX_CLIENTS:
                self._prune(now)
            return True

    def _prune(self, now: float) -> None:
        # Forget clients whose requests have all aged out so memory stays bounded.
        for client in [
            client
            for client, stamps in self._requests.items()
            if not stamps or now - stamps[-1] >= self.window
        ]:
            del self._requests[client]


# urllib3 warns with the request path and query string before each retry.
logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)


def _describe_failure(error: Exception) -> str:
    """Name a provider failure without the request URL.

    requests puts the full URL in its messages and tracebacks, and that URL can
    hold the visitor's IP address, coordinates or search text.
    """
    if isinstance(error, InvalidUpstreamPayload):
        return f"{type(error).__name__}: {error}"
    response = getattr(error, "response", None)
    if response is not None:
        return f"{type(error).__name__} status={response.status_code}"
    return type(error).__name__


def _session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=1,
        backoff_factor=0.2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        # A provider's Retry-After can be an hour; sleeping it out would hold a worker thread.
        respect_retry_after_header=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def _asset_version(static_dir: Path) -> str:
    """A stable label for the current static files, used to bust browser caches.

    It is derived from the file contents, so it only changes when an asset does
    (a random value per process would change on every serverless cold start).
    """
    explicit = os.environ.get("ASSET_VERSION")
    if explicit:
        return explicit
    digest = hashlib.sha256()
    files = sorted(path for path in static_dir.rglob("*") if path.is_file())
    for path in files:
        digest.update(path.relative_to(static_dir).as_posix().encode())
        digest.update(path.read_bytes())
    if files:
        return digest.hexdigest()[:32]
    return os.environ.get("VERCEL_DEPLOYMENT_ID") or "dev"


def _public_ip(value: str) -> str | None:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return str(address) if address.is_global else None


def _vercel_geolocation() -> dict[str, Any] | None:
    """The visitor's approximate position from the headers Vercel adds to every
    request (city-level, no outside service involved). Only call this when the
    Vercel headers are trusted."""
    headers = request.headers
    try:
        validated = validate_location_response(
            {
                "latitude": headers["X-Vercel-IP-Latitude"],
                "longitude": headers["X-Vercel-IP-Longitude"],
                # Vercel URL-encodes the city name.
                "city": urllib.parse.unquote(headers.get("X-Vercel-IP-City", "")),
                "region": headers.get("X-Vercel-IP-Country-Region", ""),
                "country_name": headers.get("X-Vercel-IP-Country", ""),
            }
        )
    except (KeyError, InvalidUpstreamPayload):
        return None
    return validated


def _client_address(trust_vercel_header: bool) -> str:
    if trust_vercel_header:
        candidate = request.headers.get(VERCEL_CLIENT_IP_HEADER, "").split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass  # Missing or malformed: fall back to the connection address.
    return request.remote_addr or "unknown"


def create_app(config: AppConfig | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    config = config or AppConfig.from_env()
    app.config["ASSET_VERSION"] = _asset_version(STATIC_DIR)
    session = _session()
    cache = TTLCache(config.cache_size)
    limiter = RateLimiter(config.rate_limit, config.rate_window)
    search_cache = TTLCache(config.cache_size)
    location_cache = TTLCache(config.cache_size)
    app.extensions["weather_cache"] = cache
    app.extensions["location_cache"] = location_cache
    app.extensions["rate_limiter"] = limiter
    app.extensions["search_cache"] = search_cache

    @app.get("/")
    def index():
        return render_template("weather_dashboard.html")

    @app.before_request
    def before_request():
        g.request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        g.request_started = time.monotonic()
        if request.endpoint not in RATE_LIMIT_EXEMPT_ENDPOINTS and not limiter.allowed(
            _client_address(config.trust_vercel_client_ip)
        ):
            return error_response(
                "rate limit exceeded",
                429,
                {"Retry-After": str(config.rate_window)},
            )

    @app.context_processor
    def inject_asset_version():
        return {"asset_version": app.config["ASSET_VERSION"]}

    @app.after_request
    def after_request(response):
        response.headers["X-Request-ID"] = g.get("request_id", "")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        if request.endpoint == "static":
            response.cache_control.clear()
            response.cache_control.public = True
            response.cache_control.max_age = STATIC_CACHE_MAX_AGE
            response.cache_control.immutable = True
        app.logger.info(
            "request method=%s path=%s status=%s duration_ms=%.2f request_id=%s",
            request.method,
            request.path,
            response.status_code,
            (time.monotonic() - g.request_started) * 1000,
            g.request_id,
        )
        return response

    @app.get("/location")
    def location():
        """Approximate the visitor's position from their IP address.

        On Vercel the position comes from Vercel's own request headers. Anywhere
        else the visitor's address (not the server's) is sent to the IP location
        provider. Private and local addresses cannot be located.
        """
        if config.trust_vercel_client_ip:
            vercel_location = _vercel_geolocation()
            if vercel_location is not None:
                return jsonify({**vercel_location, "source": "Vercel IP geolocation"})
        url = config.ip_location_url
        address = None
        if "{ip}" in url:
            address = _public_ip(_client_address(config.trust_vercel_client_ip))
            if address is None:
                return error_response("location unavailable for this address", 404)
            url = url.replace("{ip}", address)
        cache_key = ("ip", address or url)
        cached = location_cache.get(cache_key, IP_LOCATION_CACHE_TTL)
        if cached is not None:
            return jsonify({**cached, "source": "IP location"})
        try:
            response = session.get(url, timeout=config.upstream_timeout)
            response.raise_for_status()
            coordinates = validate_location_response(response.json())
        except (requests.RequestException, ValueError, TypeError, InvalidUpstreamPayload) as error:
            app.logger.error(
                "IP location request failed request_id=%s error=%s",
                g.request_id,
                _describe_failure(error),
            )
            return error_response("location service unavailable", 502)
        location_cache.set(cache_key, coordinates)
        return jsonify({**coordinates, "source": "IP location"})

    @app.get("/healthz")
    def healthz():
        return health_response()

    @app.get("/readyz")
    def readyz():
        return jsonify({"status": "ready"})

    @app.get("/search")
    def search():
        # "Springfield, Illinois, US": the name goes to the provider; each part
        # after a comma narrows the results.
        query, *rest = request.args.get("q", "").split(",")
        query = query.strip()
        qualifiers = [fold(part.strip()) for part in rest if part.strip()]
        if len(query) < 2:
            return error_response("search query must contain at least 2 characters", 400)
        latitude = request.args.get("latitude", type=float)
        longitude = request.args.get("longitude", type=float)
        affinity = {
            fold(value.strip())
            for value in request.args.get("affinity", "").split(",")[:10]
            if value.strip()
        }
        if latitude is None and longitude is None:
            latitude, longitude = 40.7128, -74.0060
        elif latitude is None or longitude is None:
            return error_response("latitude and longitude must be provided together", 400)
        assert latitude is not None and longitude is not None
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            return error_response("search coordinates are invalid", 400)
        # The provider's answer depends only on the name; ranking is per visitor.
        cache_key = (fold(query),)
        results = search_cache.get(cache_key, config.search_cache_ttl)
        if results is None:
            try:
                response = session.get(
                    config.geocoding_url,
                    params={"name": query, "count": 20, "language": "en", "format": "json"},
                    timeout=min(config.upstream_timeout, 3),
                )
                response.raise_for_status()
                results = validate_search_response(response.json())
            except (requests.RequestException, ValueError, TypeError, InvalidUpstreamPayload) as error:
                app.logger.error(
                    "Location search request failed request_id=%s error=%s",
                    g.request_id,
                    _describe_failure(error),
                )
                return error_response("location search unavailable", 502)
            search_cache.set(cache_key, results)
        ranked = rank_search_results(results, query, qualifiers, latitude, longitude, affinity, MAX_SEARCH_RESULTS)
        return jsonify({"results": ranked})

    @app.get("/reverse-location")
    def reverse_location():
        latitude = request.args.get("latitude", type=float)
        longitude = request.args.get("longitude", type=float)
        if (
            latitude is None
            or longitude is None
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
        ):
            return error_response("valid latitude and longitude are required", 400)
        # Nominatim's usage policy requires caching; 3 decimals is about 100 m.
        cache_key = ("reverse", round(latitude, 3), round(longitude, 3))
        cached = location_cache.get(cache_key, IP_LOCATION_CACHE_TTL)
        if cached is not None:
            return jsonify(cached)
        try:
            response = session.get(
                config.reverse_geocoding_url,
                params={"lat": latitude, "lon": longitude, "format": "json"},
                headers={"User-Agent": USER_AGENT},
                timeout=config.upstream_timeout,
            )
            response.raise_for_status()
            location_name = validate_reverse_location_response(response.json())
        except (requests.RequestException, ValueError, TypeError, InvalidUpstreamPayload) as error:
            app.logger.error(
                "Reverse location request failed request_id=%s error=%s",
                g.request_id,
                _describe_failure(error),
            )
            return error_response("reverse location unavailable", 502)
        location_cache.set(cache_key, location_name)
        return jsonify(location_name)

    @app.get("/weather")
    def weather():
        latitude = request.args.get("latitude", type=float)
        longitude = request.args.get("longitude", type=float)

        if latitude is None or longitude is None:
            return error_response("latitude and longitude are required numbers", 400)
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            return error_response(
                "latitude must be between -90 and 90 and longitude between -180 and 180",
                400,
            )

        cache_key = (round(latitude, 3), round(longitude, 3))
        cached = cache.get(cache_key, config.cache_ttl)
        if cached is not None:
            return jsonify(cached)

        try:
            response = session.get(
                config.open_meteo_url,
                params={
                    "latitude": latitude,
                    "longitude": longitude,
                    "current": (
                        "temperature_2m,apparent_temperature,wind_speed_10m,"
                        "wind_direction_10m,weather_code,precipitation,rain,snowfall,"
                        "relative_humidity_2m,dew_point_2m,pressure_msl,visibility,is_day,uv_index"
                    ),
                    "hourly": "temperature_2m,weather_code",
                    "daily": ",".join(DAILY_FIELDS),
                    "forecast_days": MAX_DAILY_POINTS,
                    "timezone": "auto",
                    "timeformat": "unixtime",
                    # The dashboard expects imperial and converts to metric itself.
                    "temperature_unit": "fahrenheit",
                    "wind_speed_unit": "mph",
                },
                timeout=config.upstream_timeout,
            )
            response.raise_for_status()
            data = validate_weather_response(response.json())
        except (requests.RequestException, ValueError, TypeError, InvalidUpstreamPayload) as error:
            app.logger.error(
                "Open-Meteo request failed request_id=%s error=%s",
                g.request_id,
                _describe_failure(error),
            )
            return error_response("weather service unavailable", 502)

        result = weather_response(data).get_json()
        cache.set(cache_key, result)
        return jsonify(result)

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
