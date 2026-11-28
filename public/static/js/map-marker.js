// @ts-check
// Projects weather coordinates onto the generated equirectangular map tile.
// The SVG viewBox is 360 x 142 units: 360 degrees of longitude from -180 to
// 180, and the cropped latitude range from 84N to 58S.
//
// The projection is expressed as ratios (0 to 1) of the tile, never pixels.
// The markers live inside .map-track and are placed in CSS from those ratios
// and the track's own --tile-width / --tile-height, so they always share the
// map's coordinate space. Nothing here reads the viewport or element sizes,
// which means resizing the window cannot move a marker off the map.
const MAP_PROJECTION = Object.freeze({
  north: 84,
  south: -58,
  west: -180,
  east: 180,
});

// The map repeats every 360 degrees, so a wide screen shows the same place more
// than once. One marker per copy of the tile: 8 copies cover about 14,000 CSS
// pixels of width. Extra copies sit off-screen and cost nothing.
export const MARKER_COPIES = 8;

/**
 * @param {number} latitude @param {number} longitude
 * @returns {{ x: number, y: number } | null}
 */
export const projectCoordinates = (latitude, longitude) => {
  if (
    !Number.isFinite(latitude) ||
    !Number.isFinite(longitude) ||
    latitude < -90 ||
    latitude > 90 ||
    longitude < -180 ||
    longitude > 180
  ) {
    return null;
  }

  const xRatio = (longitude - MAP_PROJECTION.west) /
    (MAP_PROJECTION.east - MAP_PROJECTION.west);
  const yRatio = (MAP_PROJECTION.north - latitude) /
    (MAP_PROJECTION.north - MAP_PROJECTION.south);
  return {
    x: Math.min(1, Math.max(0, xRatio)),
    y: Math.min(1, Math.max(0, yRatio)),
  };
};

/** @param {{ track: HTMLElement, copies?: number }} options */
export const createMapMarker = ({ track, copies = MARKER_COPIES }) => {
  const markers = Array.from({ length: copies }, (_, index) => {
    const marker = document.createElement("div");
    marker.className = "map-marker";
    marker.hidden = true;
    marker.style.setProperty("--marker-index", String(index));
    track.append(marker);
    return marker;
  });

  const clear = () => {
    markers.forEach((marker) => {
      marker.hidden = true;
    });
    track.style.removeProperty("--marker-x");
    track.style.removeProperty("--marker-y");
  };

  /** @param {number} latitude @param {number} longitude */
  const setCoordinates = (latitude, longitude) => {
    const point = projectCoordinates(latitude, longitude);
    if (!point) {
      clear();
      return;
    }

    // Ratios only: CSS multiplies them by the live tile size.
    track.style.setProperty("--marker-x", String(point.x));
    track.style.setProperty("--marker-y", String(point.y));
    markers.forEach((marker) => {
      marker.hidden = false;
    });
  };

  return { clear, setCoordinates };
};
