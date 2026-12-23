// Minimal edge in front of the Next.js server. Its only job is to make the client address trustworthy:
// any X-Forwarded-For sent by the client is replaced with the real peer address, so the backend can
// rely on it (NUM_PROXIES=1). Everything else is streamed through unchanged.
import http from "node:http";

const target = { host: "127.0.0.1", port: Number(process.env.NEXT_INTERNAL_PORT || 3001) };
const port = Number(process.env.PORT || 3000);

http
  .createServer((req, res) => {
    const headers = { ...req.headers };
    delete headers["x-real-ip"];
    delete headers["forwarded"];
    headers["x-forwarded-for"] = (req.socket.remoteAddress || "").replace(/^::ffff:/, "");
    const up = http.request({ ...target, method: req.method, path: req.url, headers }, (r) => {
      res.writeHead(r.statusCode || 502, r.headers);
      r.pipe(res);
    });
    up.on("error", () => {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" });
      res.end("Frontend is starting, try again shortly.");
    });
    req.pipe(up);
  })
  .listen(port, "0.0.0.0");
