# vfs-maquina

Máquina de automação de agendamentos VFS Global.

## Arquitectura

- **Python puro** para tudo: login, OCR, URN, agendamento, email, EMIS.
- **Facial**: Chrome real lançado por subprocess (sem Playwright/CDP) — a única forma que a Azure aceita. Posicionado num **monitor virtual** (invisível mas renderiza como visível).
- **Orquestrador**: pool de agentes concorrentes (1 conta = 1 proxy), fila de clientes, governador de ritmo. Facial serializado (semáforo) — login/OCR/URN concorrem, liveness não.

## Instalar

```bash
pip install -r requirements.txt
```

Para o facial:
- **Windows**: instala o [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver) e activa 1 monitor virtual. A máquina detecta-o sozinha.
- **Linux (cloud)**: `Xvfb` resolve o monitor virtual.

## Configurar

```bash
cp config.example.json config.json
cp contas.example.json contas.json
```

Edita `config.json` (rota, centro, chave CapSolver, cskStr) e `contas.json` (1 linha por agente: email + proxy).

Mete clientes em `passaportes/schengen/<cliente>/` (passaporte.* + face.mp4|jpg|png).

## Correr

```bash
# 1 cliente, 1 facial de cada vez (debug / confirmação)
python maquina.py --max 1 --facial 1

# 5 em paralelo, facial sempre serializado
python maquina.py --max 5 --facial 1

# visível (debug da janela)
python maquina.py --max 1 --visivel
```

## Resultados reais

Já marcou vagas reais em **moz/prt** (Portugal via Moçambique). Facial individual passa consistentemente; concorrência de liveness é limitada pela fingerprint (por isso o semáforo).

## Segurança

- `config.json`, `contas.json`, `proxies*.txt`, `estado.json`, `captura_blob_aprovado.json` e a pasta `passaportes/` estão no `.gitignore` — nunca entram no repo.
