"""MCP server do Controle de Confinamento (GMD): o sistema como ferramentas para IAs.

Qualquer cliente MCP (Claude Code, Codex, Grok, Cursor) conecta por stdio. As ferramentas e as regras estão em
`gmd_core.py`; este arquivo só as publica no protocolo MCP. Configuração e limites: veja o README desta pasta.

Rodar: `python gmd_mcp_server.py` (transporte stdio).
"""

import sys
from pathlib import Path

try:  # pacote mcp 1.x
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp 2.x: a mesma classe, com outro nome
    from mcp.server.mcpserver import MCPServer as FastMCP

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gmd_core  # noqa: E402

mcp = FastMCP("gmd")
for ferramenta in gmd_core.FERRAMENTAS:
    mcp.tool()(ferramenta)

if __name__ == "__main__":
    mcp.run()
