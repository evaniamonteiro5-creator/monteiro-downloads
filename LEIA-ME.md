# Monteiro Downloads — como colocar no ar

## Arquivos
- `index.html` — a página do site (visual, botão de seguir, espera do download normal)
- `server.py` — o servidor que baixa os vídeos (yt-dlp + ffmpeg)
- `requirements.txt` e `Dockerfile` — o que o servidor precisa pra rodar

## Mudar nome, canal ou tempo de espera
Abra `index.html` e procure **MEXA AQUI**:
- `siteName` — nome do site
- `channelName` e `channelUrl` — seu canal (o `?sub_confirmation=1` no fim do link já abre o botão "Inscrever-se")
- `normalWait` — segundos de espera pra quem não segue

No `server.py`, em **MEXA AQUI**, dá pra mudar o limite de duração e de downloads por minuto.

## Colocar no ar (pelo celular)
1. Crie uma conta grátis no GitHub e crie um repositório novo.
2. Envie os 5 arquivos pelo botão "Add file → Upload files".
3. Crie uma conta no Render (render.com), em "New → Web Service", escolha o repositório.
   O Render encontra o Dockerfile sozinho. Prefira um plano pago (Starter): o grátis "dorme" e tem pouca memória para 4K.
4. Quando terminar, o Render te dá um endereço tipo `https://monteiro-downloads.onrender.com`. Esse é o seu site.

## Se o YouTube bloquear ("Sign in to confirm you're not a bot")
Isso acontece com servidores de nuvem. Exporte os cookies de uma conta secundária do YouTube
(extensão "Get cookies.txt LOCALLY"), envie como `cookies.txt` e crie a variável de ambiente
`COOKIES_FILE=/app/cookies.txt` no Render. Use uma conta secundária, não a do seu canal.

## Atualizar o yt-dlp
As plataformas mudam sempre. Se parar de funcionar, no Render clique em "Manual Deploy → Clear build cache & deploy"
para instalar a versão mais nova do yt-dlp.
