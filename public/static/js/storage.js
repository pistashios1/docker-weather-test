// @ts-check
// localStorage can throw (private windows, blocked site data) or come back
// empty, so every caller treats it as optional.

/** @param {string} key @returns {string | null} */
export const readStorage = (key) => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};

/** @param {string} key @param {string} value */
export const writeStorage = (key, value) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage is optional */
  }
};
