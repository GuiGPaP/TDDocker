/**
 * Minimal WebSocket server — echoes messages and broadcasts JSON data.
 *
 * TD connects via websocketDAT to ws://container:8080
 * Sends JSON objects that appear as rows in TD's data_in table.
 */

const http = require("http");
const { WebSocketServer } = require("ws");

const PORT = process.env.WS_PORT || 8080;

// HTTP server for health checks
const httpServer = http.createServer((req, res) => {
  if (req.url === "/health") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ status: "ok" }));
  } else {
    res.writeHead(404);
    res.end();
  }
});

// WebSocket server
const wss = new WebSocketServer({ server: httpServer });

wss.on("connection", (ws) => {
  console.log("Client connected");

  ws.on("message", (data) => {
    const msg = data.toString();
    console.log(`Received: ${msg}`);
    // Echo back
    ws.send(JSON.stringify({ echo: msg, timestamp: Date.now() }));
  });

  ws.on("close", () => console.log("Client disconnected"));

  // Send a heartbeat every 2 seconds
  const interval = setInterval(() => {
    if (ws.readyState === ws.OPEN) {
      ws.send(JSON.stringify({ heartbeat: Date.now() }));
    }
  }, 2000);

  ws.on("close", () => clearInterval(interval));
});

httpServer.listen(PORT, () => {
  console.log(`WebSocket server listening on :${PORT}`);
});
