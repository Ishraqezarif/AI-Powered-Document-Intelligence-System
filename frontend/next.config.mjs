let backend = process.env.BACKEND_URL || "http://localhost:8000";
if (!/^https?:\/\//.test(backend)) backend = `http://${backend}`; // Render passes host:port without a scheme
export default {
  output: "standalone",
  async rewrites() { return [{ source: "/api/v1/:path*", destination: `${backend}/api/v1/:path*` }]; },
  async headers() { return [{ source: "/(.*)", headers: [{ key: "X-Content-Type-Options", value: "nosniff" }, { key: "Referrer-Policy", value: "same-origin" }] }]; },
};
