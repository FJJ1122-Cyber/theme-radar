#!/usr/bin/env node
/**
 * 零依赖静态服务器（topic-hotspot-miner-v2 专用）
 * 用法：node serve.js            # 默认 http://127.0.0.1:3211/
 *      set PORT=3212 && node serve.js
 */
'use strict';
const http = require('http');
const fs = require('fs');
const path = require('path');

const ROOT = __dirname;
const PORT = Number(process.env.PORT || 3211);
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/plain; charset=utf-8',
};

const server = http.createServer((req, res) => {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(req.url, 'http://' + HOST).pathname);
  } catch (e) {
    res.writeHead(400);
    return res.end('bad request');
  }
  if (pathname === '/') {
    res.writeHead(302, { Location: '/ai/panorama.html' });
    return res.end();
  }
  const abs = path.normalize(path.join(ROOT, pathname));
  if (!abs.startsWith(ROOT)) {
    res.writeHead(403);
    return res.end('forbidden');
  }
  fs.stat(abs, (err, st) => {
    if (!err && st.isFile()) return sendFile(abs, res);
    // SPA/目录回退
    const isPage = !path.extname(pathname);
    const fallback = path.join(ROOT, 'ai', 'panorama.html');
    if (isPage && fs.existsSync(fallback)) {
      res.writeHead(302, { Location: '/ai/panorama.html' });
      return res.end();
    }
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('404 not found: ' + pathname);
  });
});

function sendFile(file, res) {
  const ext = path.extname(file).toLowerCase();
  const type = MIME[ext] || 'application/octet-stream';
  const cache = 'no-store';
  fs.readFile(file, (err, buf) => {
    if (err) {
      res.writeHead(500);
      return res.end('read error');
    }
    res.writeHead(200, { 'Content-Type': type, 'Cache-Control': cache, 'Content-Length': buf.length });
    res.end(buf);
  });
}

server.on('error', (e) => {
  if (e.code === 'EADDRINUSE') {
    console.log('服务已经在运行: http://' + HOST + ':' + PORT + '/');
    process.exit(0);
  }
  console.error(e.message || e);
  process.exit(1);
});

server.listen(PORT, HOST, () => {
  console.log('题材雷达 v2 已启动: http://' + HOST + ':' + PORT + '/');
  console.log('题材雷达: http://' + HOST + ':' + PORT + '/ai/panorama.html');
  console.log('按 Ctrl+C 停止。');
});
