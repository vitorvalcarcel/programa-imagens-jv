# Análise de Lagartas — PIBIC

Interface local para visualizar fotos (`.HEIC`, `.JPG`, `.PNG`, `.MOV`) com zoom/rotação, vincular múltiplas fotos por indivíduo e salvar os registros diretamente na planilha compatível (`PIBIC - Lagartas(Dados_Ajustados).csv`).

## Formato da planilha gerada

Colunas: `Data;Local;Responsável;Indivíduo;Artrópode;Ave;Mamífero;Réptil;Obs;Arquivos`

- Cada tipo de predação tem sua própria coluna com a quantidade de marcas.
- Registros **sem marca** ficam com `0` nas quatro colunas de predação.

## Como usar pela primeira vez

1. Tenha o **Python 3.10+** instalado no Windows (marque *"Add Python to PATH"* na instalação).
2. Baixe o ZIP deste repositório no GitHub (`Code` → `Download ZIP`) e extraia para uma pasta no seu computador.
3. Coloque suas pastas de fotos (por dia e local) dentro da pasta `Fotos/` (criada automaticamente ao iniciar, se não existir).
4. Coloque sua planilha `.csv` (a versão já ajustada ou a planilha original `PIBIC - Lagartas(Dados).csv`) nesta mesma pasta junto ao `Iniciar_Interface.bat` (ou importe depois pelo botão **Importar CSV** na tela).
5. Dê um duplo clique em **`Iniciar_Interface.bat`**.
   - Na primeira execução, as bibliotecas necessárias (`pillow` e `pillow-heif`) são instaladas automaticamente.

## Como atualizar o sistema sem perder seus dados

1. Baixe o novo **ZIP** no GitHub (`Code` → `Download ZIP`).
2. Abra a pasta interna do ZIP e copie os arquivos (`app/`, `Iniciar_Interface.bat`, `requirements.txt`, `README.md`, `.gitignore`) para a sua pasta de trabalho, substituindo os antigos.
3. Sua pasta `Fotos/` e suas planilhas `.csv` não vão para o GitHub e continuam intactas.
