# -*- coding: utf-8 -*-
"""Diagnóstico do SDK facial — NÃO toca na VFS, NÃO gasta tentativas faciais.

Carrega o bundle local do SDK (core/facial_sdk) num Chrome headless com os mesmos
flags de SwiftShader e câmara falsa, com um token FALSO. Serve para ver:
  - QUE recurso dá 404 (o URL completo, mesmo vindo de um Web Worker do onnxruntime)
  - se o elemento azure-ai-vision-face-ui fica definido
  - mensagens de adapter/WebGPU/WebGL

Uso:  py -3.15 diag_facial.py
"""
import re
import sys
import json
import asyncio

sys.path.insert(0, ".")
from core import facial


async def main():
    httpd, porta = facial._servidor_local(facial._SDK_DIR)
    print(f"servidor local: http://127.0.0.1:{porta}/  (bundle: {facial._SDK_DIR})")
    try:
        from playwright.async_api import async_playwright
    except Exception:
        print("playwright não instalado"); return

    cfg = json.load(open("config.json", encoding="utf-8"))
    chrome_path = (cfg.get("facial") or {}).get("chromePath")

    pedidos_404, todos = [], []
    async with async_playwright() as pw:
        lk = {"headless": True, "args": [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
            "--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader",
            "--ignore-gpu-blocklist", "--enable-webgl", "--enable-unsafe-webgpu",
            "--enable-features=Vulkan,UseSkiaRenderer", "--no-sandbox",
        ]}
        if chrome_path:
            lk["executable_path"] = chrome_path
        nav = await pw.chromium.launch(**lk)
        ctx = await nav.new_context(permissions=["camera"], locale="en-US")

        # apanhar TODOS os pedidos (inclui workers) via route no contexto
        async def _rota(route):
            u = route.request.url
            todos.append(u)
            await route.continue_()
        await ctx.route("**/*", _rota)

        pg = await ctx.new_page()

        def _con(m):
            loc = ""
            try:
                l = m.location
                if l and l.get("url"):
                    loc = f"  @ {l['url']}"
            except Exception:
                pass
            t = m.text
            if "404" in t or "not found" in t.lower() or "adapter" in t.lower() or "webgpu" in t.lower() or "fail" in t.lower():
                print(f"   [console] {t}{loc}")
        pg.on("console", _con)
        pg.on("requestfailed", lambda r: print(f"   [req-falhou] {r.url}  ({r.failure})"))

        def _resp(r):
            try:
                if r.status >= 400:
                    pedidos_404.append((r.status, r.url))
                    print(f"   [resp {r.status}] {r.url}")
            except Exception:
                pass
        pg.on("response", _resp)

        await pg.add_init_script(facial._DRIVER_JS.replace("%TOKEN%", json.dumps("TOKEN_FALSO_eyJ")))
        await pg.goto(f"http://127.0.0.1:{porta}/index.html", wait_until="load", timeout=30000)

        for _ in range(25):
            fim = await pg.evaluate("window.__fim")
            if fim is not None:
                break
            await asyncio.sleep(1)

        definido = await pg.evaluate("!!customElements.get('azure-ai-vision-face-ui')")
        print("\n================ RESUMO ================")
        print("elemento azure-ai-vision-face-ui definido?", definido)
        print("window.__fim:", json.dumps(fim, ensure_ascii=False)[:200] if fim else None)
        print("\n-- pedidos 4xx/5xx --")
        for st, u in pedidos_404:
            print(f"   {st}  {u}")
        print("\n-- todos os pedidos únicos (p/ ver o que o SDK carrega) --")
        for u in sorted(set(todos)):
            if any(k in u for k in ("facelivenessdetector", ".wasm", ".js", ".json", ".onnx", "127.0.0.1", "cognitiveservices", "azure")):
                print("   ", u[:140])
        await ctx.close(); await nav.close()
    httpd.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
