// Preloaded into the web server (NODE_OPTIONS=--require). On every incoming HTTP request it
// overwrites the x-fp-peer header with the TCP peer of the socket, so the API proxy can tell
// whether the connection came from the tunnel or a local proxy (private/loopback) or from
// anywhere else. Any x-fp-peer a client sent is discarded first.
const http = require("node:http");

const originalEmit = http.Server.prototype.emit;
http.Server.prototype.emit = function (event, req, ...rest) {
  if (event === "request" && req && req.headers) {
    delete req.headers["x-fp-peer"];
    req.headers["x-fp-peer"] = (req.socket && req.socket.remoteAddress) || "";
  }
  return originalEmit.call(this, event, req, ...rest);
};
