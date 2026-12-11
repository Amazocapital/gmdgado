# Servidor de sincronização

Python **3.10+**, FastAPI, uvicorn e SQLite da biblioteca padrão. Execute a partir da raiz do repositório:

```sh
python -m pip install -r server/requirements.txt
python -m server.manage criar-fazenda "Minha fazenda" --dono-nome "Alexandre" --dono-login alexandre
python -m uvicorn server.app:app --port 8765
```

Acesse `http://localhost:8765`. O CLI pede a senha sem eco; `--senha` também existe para automação, mas pode ficar no histórico do terminal. O cadastro por convite não depende da chave de instalação. Não existe usuário ou senha padrão.

| Variável | Padrão / função |
|---|---|
| `GMD_DB` | `server/data/gmd.sqlite3`, relativo à localização do módulo; um caminho configurado relativo usa o diretório de execução |
| `GMD_SETUP_KEY` | Ausente: criação de fazenda pela API desabilitada (403); CLI continua disponível |
| `GMD_CORS_ORIGINS` | Vazio: mesma origem. Lista exata separada por vírgulas, por exemplo `capacitor://localhost,http://localhost:8765` |
| `GMD_STATIC_DIR` | Raiz do repositório; serve apenas index, sw.js, manifest, icons e fonts |

As variáveis são lidas na criação da aplicação; reinicie o serviço após alterá-las. Todos os dados, tokens (apenas SHA-256), hashes scrypt e falhas de login ficam no SQLite. Tokens não expiram automaticamente. A troca de senha preserva a sessão atual e revoga as outras; a redefinição pelo CLI revoga todas. Remoção de membro preserva o histórico, desativa a conta e troca o convite automaticamente para impedir reingresso pelo código antigo. O dono obtém o novo código em `/api/me`. Senha atual incorreta retorna 400, sem invalidar a sessão.

```sh
python -m server.manage listar
python -m server.manage redefinir-senha alexandre
python -m server.manage criar-token assistente --aparelho "MCP"   # token de integração; aparece uma única vez
python -m server.manage listar-tokens                             # sessões ativas, sem mostrar os tokens
python -m server.manage backup /var/backups/gmd-2026-12-09.sqlite3
python -m pip install pytest httpx
python -m pytest server/tests -q
```

O backup usa `sqlite3.Connection.backup`, inclui transações confirmadas no WAL e recusa sobrescrever o destino. Outra opção: `sqlite3 /var/lib/gmd/gmd.sqlite3 ".backup '/var/backups/gmd.sqlite3'"`. Não copie apenas o arquivo `.sqlite3` enquanto o serviço estiver gravando. Para restaurar, pare o serviço, preserve o banco antigo e seus arquivos `-wal`/`-shm`, coloque o backup como `GMD_DB` com o proprietário correto e reinicie. O backup contém dados e sessões: restrinja suas permissões.

Exemplo `/etc/systemd/system/gmd.service` (crie antes o usuário de serviço `gmd`, a pasta `/opt/gmd` e o virtualenv `/opt/gmd/.venv`):

```ini
[Unit]
Description=Controle de Confinamento
After=network.target

[Service]
User=gmd
Group=gmd
WorkingDirectory=/opt/gmd
StateDirectory=gmd
Environment=GMD_DB=/var/lib/gmd/gmd.sqlite3
Environment=GMD_STATIC_DIR=/opt/gmd
EnvironmentFile=-/etc/gmd.env
ExecStart=/opt/gmd/.venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8765 --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=on-failure
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/gmd

[Install]
WantedBy=multi-user.target
```

Use `/etc/gmd.env` (permissões 600) para a chave de instalação, se necessária; escolha pelo menos 32 caracteres aleatórios. Após instalar: `sudo systemctl daemon-reload` e `sudo systemctl enable --now gmd`. Para administrar o mesmo banco, rode o CLI como `gmd` com `GMD_DB=/var/lib/gmd/gmd.sqlite3` e o Python do virtualenv.

Trecho nginx dentro do `server` HTTPS já configurado (certificado e domínio próprios):

```nginx
location /api/ {
    client_max_body_size 2m;
    error_page 413 = @gmd_body_too_large;
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
location @gmd_body_too_large {
    default_type application/json;
    add_header Cache-Control no-store always;
    add_header X-Content-Type-Options nosniff always;
    return 413 '{"erro":"O corpo da requisição pode ter no máximo 2 MB."}';
}
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

O `proxy_pass` sem barra final mantém `/api/`. O nginx sobrescreve `X-Forwarded-For`; o uvicorn confia apenas no proxy local. Isso preserva o limite por IP sem aceitar cabeçalhos forjados de clientes diretos. A lista branca continua no backend; não configure `root`/`alias` que exponha todo o repositório.

O sync valida toda a requisição antes de gravar, usa JSON canônico (UTF-8, chaves ordenadas), conserva tombstones e serializa escritores com `BEGIN IMMEDIATE`. A página normal tem até 3000 registros; vencedores de conflitos rejeitados podem acrescentar até 2000 registros, sem repetir um registro já presente. Em `more: true`, use o `rev` da resposta e `changes: []` para continuar. `cfg` usa obrigatoriamente o id `cfg`. O export inclui todas as coleções, inclusive vazias, para qualquer usuário autenticado da fazenda conforme o contrato.

Pré-contrato por link (`server/assinaturas.py`, tabela `assinaturas`, fora do sync): `POST /api/assinaturas` (dono ou membro) congela o documento montado pelo app (`contratoDoc`) com hash SHA-256 e devolve um token; um link pendente por negócio, o anterior é cancelado. `GET /api/assinaturas?neg=` lista os da fazenda; `POST /api/assinaturas/{token}/cancelar` cancela. A página pública `GET /assinar/{token}` (`assinar.html`, sem conta) lê `GET /api/publico/assinatura/{token}` e assina em `POST` com nome completo, CPF/CNPJ válido, aceite e o desenho em PNG (até 300 KB); ficam a hora, o IP e o aparelho. Assinatura eletrônica simples (MP 2.200-2/2001, art. 10, § 2º).

Limites adicionais de texto: nome da fazenda 120 caracteres e rótulo do aparelho 120; senhas têm mínimo 6 e respeitam o limite geral do corpo. O parser recusa inteiros com mais de 4300 dígitos, inclusive nas versões antigas do Python 3.10. Arquivos públicos não seguem symlinks. Use nomes versionados para atualizar ícones/fontes com cache longo. Testes usam bancos e arquivos estáticos temporários, sem depender dos dados de produção.

## Níveis de acesso

| Papel | Lê | Grava em `/api/sync` |
|---|---|---|
| `dono` | tudo | tudo; administra convite, membros e papéis |
| `membro` | tudo | tudo (padrão de quem entra por convite) |
| `tratador` | tudo | só `pesagens`, `tratos`, `leituras`, `sanidade`, `manejos` |
| `consulta` | tudo | nada |

- `POST /api/farm/membros/{user_id}/papel` com `{"papel": "membro"|"tratador"|"consulta"}` (só o dono). Vale na próxima requisição do usuário, sem revogar tokens.
- A resposta de `/api/sync` traz `"papel"` com o papel atual. Uma alteração não permitida ao papel devolve 403 e nada é aplicado.
- O tratador recebe todos os dados; esconder custos dele é feito na interface, não no servidor.
- CLI: `python -m server.manage definir-papel LOGIN PAPEL`.

