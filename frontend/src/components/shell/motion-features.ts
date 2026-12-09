// The animation feature set, loaded after first paint by LazyMotion in app-shell. domMax, because the
// shell uses layout and shared-layout animations (the sliding nav pill, list reordering); the smaller
// domAnimation set has neither. Until it arrives the `m` components render as plain elements.
export { domMax as default } from "motion/react";
