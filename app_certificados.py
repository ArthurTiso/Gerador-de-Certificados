# app_certificados.py
# Streamlit app to generate certificates in PDF from a template image and a list of names.
# The names can come from a spreadsheet (.xlsx or .csv) with a column named 'nome',
# or be typed one by one in the app.
#
# Requirements (put in requirements.txt):
# streamlit
# pillow
# pandas
# openpyxl
# PyPDF2
#
# How to run:
# 1. Create a virtualenv and install requirements:
#    python -m venv .venv
#    source .venv/bin/activate   (on Windows: .venv\Scripts\activate)
#    pip install -r requirements.txt
# 2. Run the app:
#    streamlit run app_certificados.py
#
# Structure:
# - app_certificados.py -> interface (Streamlit)
# - gerador_core.py     -> regras de negócio (nomes, renderização e exportação)
#
# Notes about fonts:
# The app lists the .ttf/.otf files inside the 'fonts/' folder. If none is found it tries Arial (arial.ttf)
# and, as a last resort, Pillow's default font.

import io
import os
from datetime import datetime

import streamlit as st
from PIL import Image

from gerador_core import (
    ConfigTexto,
    EXTENSOES_PLANILHA,
    FONTE_PADRAO,
    exportar_pdf_unico,
    exportar_zip,
    gerar_pdfs,
    ler_nomes_planilha,
    listar_fontes,
    normalizar_nomes,
    renderizar_certificado,
)

st.set_page_config(page_title="Gerador de Certificados", page_icon=":material/workspace_premium:", layout="wide")

# Ajustes que o tema (.streamlit/config.toml) não cobre.
st.html(
    """
    <style>
    .stMainBlockContainer { max-width: 1600px; padding: 1.25rem 2rem 1rem; }

    /* O título fica na mesma faixa do menu do Streamlit, sem ser coberto por ele */
    [data-testid="stHeader"] { background: transparent; }

    /* Painel de controles: largura fixa. O certificado ocupa todo o resto. */
    .st-key-painel { background: light-dark(#FAFBFC, #18232F); }
    [data-testid="stColumn"]:has(.st-key-painel) { flex: 0 0 380px; min-width: 0; }
    [data-testid="stColumn"]:has(.st-key-preview) { flex: 1 1 0; min-width: 0; }

    /* O certificado usa o maior tamanho que couber na tela, em qualquer proporção */
    .st-key-preview div:has(> [data-testid="stImage"]),
    .st-key-preview [data-testid="stImage"],
    .st-key-preview [data-testid="stImageContainer"] { width: 100%; max-width: none; }
    .st-key-preview img {
        width: min(100%, (100vh - 11.5rem) * var(--proporcao)) !important;
        max-width: none;
        height: auto;
        margin: 0 auto;
        box-shadow: 0 2px 16px rgba(15, 30, 50, 0.12);
    }
    .preview-vazio {
        display: flex;
        align-items: center;
        justify-content: center;
        aspect-ratio: 297 / 210;
        max-width: 100%;
        max-height: calc(100vh - 11.5rem);
        margin: 0 auto;
        padding: 1.5rem;
        border: 2px dashed light-dark(#B4C1CE, #40546A);
        border-radius: 0.5rem;
        text-align: center;
    }

    /* Telas estreitas: certificado em cima, controles embaixo */
    @media (max-width: 900px) {
        .stMainBlockContainer { padding: 1.25rem 1rem; }
        [data-testid="stHorizontalBlock"]:has(.st-key-painel) { flex-direction: column; }
        [data-testid="stColumn"]:has(.st-key-painel),
        [data-testid="stColumn"]:has(.st-key-preview) { flex: 0 0 auto; width: 100%; }
        [data-testid="stColumn"]:has(.st-key-preview) { order: -1; }
    }
    </style>
    """
)

ORIGEM_PLANILHA = "Planilha"
ORIGEM_MANUAL = "Digitar nomes"
FORMATO_ZIP = "Um PDF por nome"
FORMATO_UNICO = "PDF único"
NOME_EXEMPLO = "Nome Inserido"

# Estado da lista de nomes digitados (persiste entre as execuções do Streamlit)
if "nomes_manuais" not in st.session_state:
    st.session_state.nomes_manuais = []

# Nome do arquivo de saída
if "output_zip_name" not in st.session_state:
    st.session_state.output_zip_name = f"certificados_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"


@st.cache_data(show_spinner=False)
def abrir_template(conteudo):
    """Decodifica o template apenas uma vez por arquivo enviado."""
    return Image.open(io.BytesIO(conteudo)).convert("RGBA")


@st.fragment
def configuracoes_texto(template, nome_preview, preview_placeholder):
    """Configurações do texto + pré-visualização.

    Por ser um fragment, mexer nestes controles recarrega apenas este trecho
    (e a imagem de pré-visualização), e não a página inteira.
    """
    font_names = listar_fontes("fonts")
    if not font_names:
        st.warning("Nenhuma fonte encontrada na pasta 'fonts/'.")
        font_path = FONTE_PADRAO
    else:
        font_path = os.path.join("fonts", st.selectbox("Fonte", font_names, format_func=lambda f: os.path.splitext(f)[0]))

    default_font_size = st.slider("Tamanho da fonte", min_value=20, max_value=180, value=48)
    fix_size = st.checkbox(
        "Usar tamanho fixo para todos os nomes",
        value=True,
        key="tamanho_fixo",
        help="Desmarque para reduzir a fonte dos nomes que passarem da largura máxima.",
    )
    max_width_pct = st.slider(
        "Largura máxima do nome",
        min_value=40,
        max_value=95,
        value=80,
        format="%d%%",
        disabled=fix_size,
        help="Porcentagem da largura da imagem. Só vale quando o tamanho não é fixo.",
    )

    # Posição do nome, em porcentagem da imagem
    x_pos_pct = st.slider("Posição horizontal", min_value=0, max_value=100, value=50, format="%d%%")
    y_pos_pct = st.slider("Posição vertical", min_value=0, max_value=100, value=43, format="%d%%")

    config = ConfigTexto(
        font_path=font_path,
        font_size=default_font_size,
        max_width_pct=max_width_pct,
        x_pct=x_pos_pct,
        y_pct=y_pos_pct,
        tamanho_fixo=fix_size,
    )
    # Guarda a configuração para a geração dos certificados (fora do fragment)
    st.session_state.config_texto = config

    if template is None:
        preview_placeholder.html(
            '<div class="preview-vazio">Envie a imagem do certificado na aba Modelo para começar.</div>'
        )
    else:
        preview_placeholder.image(renderizar_certificado(template, nome_preview, config), width="stretch")


# Callbacks da lista manual

def adicionar_nome():
    """Adiciona o nome digitado à lista e limpa o campo (chamado ao apertar Enter ou 'Adicionar')."""
    novos = normalizar_nomes([st.session_state.campo_nome])
    if novos:
        nome = novos[0]
        if nome in st.session_state.nomes_manuais:
            st.session_state.aviso_nome = f"'{nome}' já estava na lista e foi adicionado novamente."
        st.session_state.nomes_manuais.append(nome)


def remover_nome(indice):
    st.session_state.nomes_manuais.pop(indice)


def limpar_nomes():
    st.session_state.nomes_manuais = []


# --- Página ---

st.title("Gerador de Certificados", anchor=False)

col_painel, col_preview = st.columns([1, 2], gap="medium")

with col_preview, st.container(key="preview"):
    preview_placeholder = st.empty()
    legenda_preview = st.empty()

with col_painel, st.container(border=True, key="painel"):
    aba_modelo, aba_nomes, aba_texto, aba_exportar = st.tabs(["Modelo", "Nomes", "Texto", "Exportar"])

    with aba_modelo:
        uploaded_image = st.file_uploader("Imagem do modelo (PNG ou JPG)", type=["png", "jpg", "jpeg"])

    # Cada origem só precisa produzir uma lista de nomes; o restante do fluxo é o mesmo.
    nomes = []
    erro_nomes = None

    with aba_nomes:
        origem = st.radio("Origem dos nomes", [ORIGEM_PLANILHA, ORIGEM_MANUAL], horizontal=True)

        if origem == ORIGEM_PLANILHA:
            uploaded_sheet = st.file_uploader(
                "Planilha com uma coluna chamada 'nome'", type=list(EXTENSOES_PLANILHA)
            )
            if uploaded_sheet is not None:
                try:
                    nomes, aviso = ler_nomes_planilha(uploaded_sheet, uploaded_sheet.name)
                    if aviso:
                        st.warning(aviso)
                    st.caption(f"{len(nomes)} nome(s) encontrado(s) na planilha.")
                except ValueError as e:
                    erro_nomes = str(e)
                    st.error(erro_nomes)
        else:
            with st.form("form_nome", clear_on_submit=True, border=False):
                col_campo, col_botao = st.columns([5, 3], vertical_alignment="bottom")
                col_campo.text_input(
                    "Nome (Enter adiciona)",
                    key="campo_nome",
                    placeholder="Ex.: Maria da Silva",
                )
                col_botao.form_submit_button("Adicionar", on_click=adicionar_nome, width="stretch")

            if "aviso_nome" in st.session_state:
                st.warning(st.session_state.pop("aviso_nome"))

            nomes = list(st.session_state.nomes_manuais)
            if nomes:
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    st.caption(f"{len(nomes)} nome(s) na lista.", width="content")
                    st.button("Limpar lista", type="tertiary", on_click=limpar_nomes)

                with st.container(height=min(34 + 56 * len(nomes), 320)):
                    for i, nome in enumerate(nomes):
                        with st.container(
                            horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"
                        ):
                            st.text(f"{i + 1}. {nome}", width="stretch")
                            st.button(
                                "",
                                icon=":material/close:",
                                type="tertiary",
                                key=f"remover_{i}",
                                on_click=remover_nome,
                                args=(i,),
                                help=f"Remover {nome}",
                            )
            else:
                st.caption("Nenhum nome adicionado ainda.")

    image = abrir_template(uploaded_image.getvalue()) if uploaded_image is not None else None
    # Mostra o primeiro nome real da lista, quando houver
    nome_preview = nomes[0] if nomes else NOME_EXEMPLO
    if image is not None:
        # Largura / altura do modelo, usada no CSS para dimensionar a pré-visualização
        st.html(f"<style>:root {{ --proporcao: {image.width / image.height:.4f}; }}</style>")
        legenda_preview.caption(
            "Exemplo com o primeiro nome da lista." if nomes else "Exemplo com um nome fictício.",
            text_alignment="center",
        )

    with aba_texto:
        configuracoes_texto(image, nome_preview, preview_placeholder)
    config = st.session_state.config_texto

    with aba_exportar:
        formato = st.radio("Formato", [FORMATO_ZIP, FORMATO_UNICO], horizontal=True)
        gerar_pdf_unico = formato == FORMATO_UNICO

        output_zip_name = st.text_input(
            "Nome do arquivo .zip",
            key="output_zip_name",
            disabled=gerar_pdf_unico,
        )

        generate_btn = st.button("Gerar certificados", type="primary", width="stretch")

        if generate_btn:
            if image is None:
                st.warning("Envie o modelo do certificado antes de gerar.")
            elif erro_nomes:
                st.error(erro_nomes)
            elif not nomes:
                if origem == ORIGEM_PLANILHA:
                    st.warning("Envie uma planilha com pelo menos um nome válido antes de gerar.")
                else:
                    st.warning("Adicione pelo menos um nome à lista antes de gerar.")
            else:
                # Geração dos certificados
                with st.spinner(f"Gerando {len(nomes)} certificado(s)..."):
                    pdf_list = gerar_pdfs(image, nomes, config)

                # --- Unir ou compactar ---
                # on_click="ignore" mantém o botão na tela depois do download.
                if gerar_pdf_unico:
                    merged_pdf = exportar_pdf_unico(pdf_list)
                    st.success(f"PDF único com {len(nomes)} certificado(s) pronto.")
                    st.download_button(
                        "Baixar PDF único",
                        data=merged_pdf,
                        file_name="certificados_unificados.pdf",
                        mime="application/pdf",
                        icon=":material/download:",
                        width="stretch",
                        on_click="ignore",
                    )
                else:
                    zip_buffer = exportar_zip(nomes, pdf_list)
                    st.success(f"{len(nomes)} certificado(s) pronto(s).")
                    st.download_button(
                        "Baixar todos os PDFs (.zip)",
                        data=zip_buffer,
                        file_name=output_zip_name,
                        mime="application/zip",
                        icon=":material/download:",
                        width="stretch",
                        on_click="ignore",
                    )

st.caption(
    "Desenvolvido por **Arthur de Morais** com Pillow e Streamlit · "
    "[GitHub](https://github.com/ArthurTiso) · "
    "[LinkedIn](https://www.linkedin.com/in/arthur-de-morais-marques-222308306/)"
)
