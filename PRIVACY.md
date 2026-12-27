# Privacy

Weather Lookup is a small, non-commercial weather dashboard. It has no
accounts, no analytics, no ads, no cookies and no tracking scripts, and it
has no database of visitors. This page explains the
data it does handle, who receives it, and how long it is kept.

It applies to the live demo at <https://docker-weather-test.vercel.app/>. For
other copies, the operator is whoever runs them, and the details depend on the
hosting (see [Running another copy](#running-another-copy)).

## What the server receives

| Data | Why | Kept |
| --- | --- | --- |
| The visitor's IP address | To estimate the city on a first visit, and to apply the per-visitor rate limit (60 requests a minute). | In memory. The rate limit counts the last minute, and an ipapi.co result is reused for up to 1 hour; old entries can stay until pushed out or the server restarts. Not written to the app's logs. |
| Search text, and the coordinates of the place being viewed | To find matching cities, rank them by distance, and fetch the weather. | Cached in memory, keyed by the place rather than the visitor. Search results are reused for 5 minutes and weather for 30 seconds. |
| The names of recent picks (up to five) | Sent with a search so earlier choices rank higher. | Not kept; used for that one request. |
| Precise coordinates, only after **Use my location** is clicked and allowed | To fetch the weather there and turn the coordinates into a place name. | The place name is cached in memory and reused for 1 hour, keyed by coordinates rounded to about 100 m. |

## Logs

The app logs one line per request with the method, path, status, duration and
a random request ID. When a call to a weather or location service fails, it
also logs which call failed and the kind of error. Neither includes IP
addresses, query strings, coordinates or search text.

The hosting provider may keep its own request logs under its own policy.

## Who else receives data

The server, not the browser, talks to these services. The page loads
nothing from other sites.

| Service | What it receives | When |
| --- | --- | --- |
| [Vercel](https://vercel.com/legal/privacy-policy) (hosting) | Every request, including the visitor's IP address, as with any web host. Vercel's request headers also give the app an approximate city. | Every visit. |
| [ipapi.co](https://ipapi.co/privacy/) | The visitor's public IP address. | Only if Vercel's location headers are missing when the estimate is needed. |
| [Open-Meteo](https://open-meteo.com/en/terms) | The search text and the coordinates of the place being viewed. | On each search and weather lookup. |
| [OpenStreetMap Nominatim](https://osmfoundation.org/wiki/Privacy_Policy) | Precise coordinates. | Only after **Use my location** is clicked and allowed. |

Open-Meteo and Nominatim see requests from the server, not from the
visitor's IP address.

## What the browser stores

The page uses the browser's local storage, which stays on the device and is
never sent anywhere by itself.

| Key | What | Kept |
| --- | --- | --- |
| `last-location` | The last place picked, so the page opens there next time. | 30 days |
| `user-location` | The position from **Use my location**, so the page doesn't ask again on every refresh. | 15 minutes |
| `recent-places` | The last five picks, shown under **Recent places**. | Until cleared |
| `weather-units` | °F · mph or °C · km/h. | Until cleared |
| `weather-map-animation` | Whether the background map moves. | Until cleared |

To remove all of it, clear this site's data in the browser settings.

## Choices

- Deny the browser's location prompt. The page keeps the place already shown,
  or falls back to the city-level estimate or New York.
- Search for a city instead of sharing a location.
- Use a private window, so nothing stays in local storage after it closes.

## Running another copy

In a self-hosted deployment, that host replaces Vercel above. Outside
Vercel, the visitor's IP address goes to ipapi.co when the page needs an
estimate (`IP_LOCATION_URL` selects another provider). Gunicorn in the Docker image keeps
no access log by default, but a reverse proxy in front of it may. See the
[README](README.md#configuration) for the settings.

## Changes and contact

Changes to this page are tracked in the repository's history. For questions,
open an issue at
<https://github.com/pistashios1/docker-weather-test/issues>.
