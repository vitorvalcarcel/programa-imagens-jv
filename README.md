# Análise de Lagartas — PIBIC

Interface local para visualizar fotos (`.HEIC`, `.JPG`, `.PNG`, `.MOV`) com zoom/rotação, vincular múltiplas fotos por lagarta e salvar os registros diretamente na planilha compatível (`PIBIC - Lagartas(Dados_Ajustados).csv`).

## Como usar pela primeira vez

1. Tenha o **Python 3.10+** instalado no Windows (marque *"Add Python to PATH"* na instalação).
2. Coloque suas pastas de fotos (por dia e local) dentro da pasta `Fotos/` (criada automaticamente ao iniciar, se não existir).
3. Se você já tiver uma planilha (`.csv` antigo ou ajustado), coloque-a nesta mesma pasta ou importe direto pelo botão **Importar CSV** na interface.
4. Dê um duplo clique em **`Iniciar_Interface.bat`**.
   - Na primeira execução, as bibliotecas necessárias (`pillow` e `pillow-heif`) são instaladas automaticamente.
   - Se `PIBIC - Lagartas(Dados_Ajustados).csv` ainda não existir e houver um `PIBIC - Lagartas(Dados).csv` na pasta, ele é convertido e importado automaticamente sem alterar o arquivo original.

## Como atualizar o sistema sem perder seus dados

1. Baixe o novo **ZIP** do repositório no GitHub (`Code` -> `Download ZIP`).
2. Extraia o conteúdo do ZIP **por cima desta pasta**, substituindo `Iniciar_Interface.bat`, `requirements.txt`, `README.md` e a pasta `app/`.
3. Sua pasta `Fotos/` e suas planilhas `.csv` não são versionadas no Git e continuam intactas.
