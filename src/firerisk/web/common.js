export const RAMP = ["#fbeee3", "#edc0a0", "#e09a6e", "#c97244", "#a44c24", "#6f2c11"]; // one hue, light to dark

import { request } from "./source.js";

export const $ = (id) => document.getElementById(id);
export const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};

export const svg = (tag, attributes = {}, ...children) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
};

export async function get(url) {
  const r = await request(url);
  if (!r.ok) throw new Error(`HTTP ${r.status} for ${url}`);
  return r.json();
}

/** Legend rows for fixed class limits: `has` says which values belong to a row. */
export function bands({ breaks, colors = RAMP, low }, unit) {
  const ramp = low ? [...colors].reverse() : colors;
  return ramp.map((color, i) => {
    const from = breaks[i - 1] ?? -Infinity, to = breaks[i] ?? Infinity;
    return { color, from, to, has: (v) => v >= from && v < to,
      label: i === 0 ? `under ${to}${unit}` : i === breaks.length ? `${from}${unit} or more` : `${from} to ${to}${unit}` };
  });
}
