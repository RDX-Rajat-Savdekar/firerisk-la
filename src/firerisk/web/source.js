// Where the page's numbers come from. Here it asks the API beside it. The public copy of the site has no
// server, so `python -m firerisk.export_site` puts public-source.js in this file's place.
export const IS_PUBLIC = false;
export const request = (path, options) => fetch(path, options);
