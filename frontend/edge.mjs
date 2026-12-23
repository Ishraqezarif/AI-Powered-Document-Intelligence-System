// Minimal edge in front of the Next.js server. Its only job is to make the client address trustworthy:
// X-Forwarded-For sent by a client is replaced with the real peer address. If the peer is one of
// EDGE_TRUSTED_PEERS (comma-separated IPs of an upstream proxy you control, which overwrites the header itself),
// the header is kept and the peer is appended instead. Everything else is streamed through unchanged.
import http from "node:http";
import { pipeline } from "node:stream";

const target = { host: "127.0.0.1", port: Number(process.env.NEXT_INTERNAL_PORT || 3001) };
const port = Number(process.env.PORT || 3000);
const trusted = new Set((process.env.EDGE_TRUSTED_PEERS || "").split(",").map((s) => s.trim()).filter(Boolean));
const IDLE_MS = Number(process.env.EDGE_IDLE_TIMEOUT_MS || 120000);

http
  .createServer((req, res) => {
    const peer = (req.socket.remoteAddress || "").replace(/^::ffff:/, "");
    const headers = { ...req.headers };
    delete headers["x-real-ip"];
    delete headers["forwarded"];
    headers["x-forwarded-for"] = trusted.has(peer) && req.headers["x-forwarded-for"]
      ? `${req.headers["x-forwarded-for"]}, ${peer}`
      : peer;
    const up = http.request({ ...target, method: req.method, path: req.url, headers }, (r) => {
      res.writeHead(r.statusCode || 502, r.headers);
      pipeline(r, res, () => {});
    });
    up.setTimeout(IDLE_MS, () => up.destroy(new Error("upstream idle timeout")));
    up.on("error", () => {
      if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" });
      res.end("Frontend is starting, try again shortly.");
    });
    // Client went away before the response finished: stop the upstream request too.
    res.on("close", () => { if (!res.writableFinished) up.destroy(); });
    pipeline(req, up, () => {});
  })
  .listen(port, "0.0.0.0");
