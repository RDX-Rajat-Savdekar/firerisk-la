export const RAMP = ["#fbeee3", "#edc0a0", "#e09a6e", "#c97244", "#a44c24", "#6f2c11"]; // one hue, light to dark

export const $ = (id) => document.getElementById(id);
export const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
