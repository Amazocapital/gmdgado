# Android — Controle de Confinamento

TWA que abre `https://ruralcafepainel.com.br/gmd/`, com fallback para Custom Tabs.
Pacote `br.com.ruralcafe.confinamento`, versão **1.0.0 (1)**, Android **7.0/API 24+**,
target API **36**. Sem delegação de notificações/localização ou integração de cobrança.
Inclui os atalhos **Trato de hoje** e **Lotes** no Android 7.1+. O conteúdo e o funcionamento offline
vêm do PWA: o primeiro acesso precisa de internet e do site publicado.

## Reconstruir no Windows

Requisitos: Android Studio com JDK 21 (ou JDK 17), SDK Platform 36, Build Tools
36.1.0 e Platform Tools. Na raiz do repositório:

```powershell
powershell -ExecutionPolicy Bypass -File .\android\build.ps1
```

O script baixa Gradle 8.13 com checksum fixo para `.tools/`, usa AGP 8.13.2 e
Android Browser Helper 2.8.0, executa build/lint e gera:

- `dist/confinamento-1.0.0.apk`: APK de release assinado (v2 e v3).
- `dist/confinamento-1.0.0.aab`: bundle assinado para uso futuro na Play Store.
- `dist/assetlinks.json`: associação entre o site e o certificado do APK.
- `dist/verification/`: saídas de assinatura, metadados e inventário ADB.

JAVA_HOME, ANDROID_HOME, PATH e cache do Gradle são ajustados somente no processo
e restaurados ao terminar. Não instala nada globalmente ou em dispositivos.
É possível informar `-JdkHome`, `-SdkHome` e `-SigningDirectory`. As dependências
estão travadas em `app/gradle.lockfile`; `-UpdateDependencyLocks` atualiza a trava.
Os dois PNGs em `app/src/main/res/` são cópias dos ícones locais do PWA.

## Chave de assinatura

A chave está fora do Git: `%USERPROFILE%\.gmd-android\confinamento-release.jks`,
alias `confinamento`. A senha fica em `senha.txt`, na mesma pasta, e é lida pelas
ferramentas sem aparecer nos comandos ou no projeto. RSA 2048, validade de 30 anos.
**Faça backup seguro dos dois arquivos juntos**: perder a chave impede atualizar
as instalações existentes. Nunca envie a senha ou o keystore para o repositório.

O build normal exige a chave existente. `-InitializeSigningKey` é reservado ao
primeiro release e nunca substitui um keystore existente. Em outra máquina,
restaure o backup antes de reconstruir.

## Instalar no celular

Copie `dist/confinamento-1.0.0.apk` para o Android e abra o arquivo. Se solicitado,
habilite **Instalar apps desconhecidos** para o navegador/gerenciador de arquivos
usado e confirme a instalação. Mantenha um navegador compatível, como o Chrome,
instalado e atualizado. O nome na tela inicial é **Confinamento**.

## Publicar assetlinks

Sirva o conteúdo de `dist/assetlinks.json` em:

`https://ruralcafepainel.com.br/.well-known/assetlinks.json`

Esse endereço fica na raiz do domínio, fora de `/gmd/`. Deve responder HTTPS 200,
sem autenticação/redirecionamento, com `Content-Type: application/json`. Se o
domínio já tiver associações, acrescente esta entrada ao array existente.
Sem a associação válida, o navegador exibe a barra de endereço em vez da TWA
verificada. Não houve publicação automática deste arquivo.

Para Play App Signing, inclua também o SHA-256 do certificado de assinatura
fornecido pela Play Console; ele pode ser diferente da chave usada neste APK.
O AAB não é um arquivo para instalar diretamente no celular.

Referências: [Android Browser Helper](https://github.com/GoogleChrome/android-browser-helper)
e [compatibilidade do AGP 8.13](https://developer.android.com/build/releases/agp-8-13-0-release-notes).
