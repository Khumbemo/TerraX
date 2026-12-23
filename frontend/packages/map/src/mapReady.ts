/** Fired on window once the map has loaded, so that decorative downloads (SpaceBackground) do not compete with it. Its own
 * module, so that waiting for it does not pull the map library into the first download. */
export const MAP_READY = 'terrax:map-ready';
