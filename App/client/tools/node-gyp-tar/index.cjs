"use strict";

const tar = require("official-tar");

// node-gyp 12 passes its downloaded headers to the last stage of pipeline().
// tar 8 takes that stream as input. See nodejs/node-gyp#3396.
exports.extract = function extract(options) {
  if (options.file) return tar.extract(options);
  return (source) => tar.extract({ ...options, input: source });
};
