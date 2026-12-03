import streamlit as st
import pdfplumber
import pandas as pd
import sqlite3
import re
import html
from datetime import datetime
from PIL import Image, ImageOps, ImageEnhance
from pyzbar.pyzbar import decode
import pytesseract
from fpdf import FPDF

# Configuração da página otimizada para celular
st.set_page_config(
    page_title="Conferência Patrimonial - TRE/PR",
    page_icon="⚖️",
    layout="centered",
    initial_sidebar_state="collapsed"
)

# CSS customizado com identidade visual institucional e botões mobile
st.markdown("""
<style>
    .tre-header {
        background: linear-gradient(135deg, #0b2d5c 0%, #164a8a 100%);
        color: #ffffff;
        padding: 14px 16px;
        border-radius: 12px;
        border-bottom: 4px solid #d4af37;
        margin-bottom: 14px;
        display: flex;
        align-items: center;
        gap: 14px;
        box-shadow: 0 2px 6px rgba(11, 45, 92, 0.18);
    }
    .tre-emblem {
        flex-shrink: 0;
        width: 54px;
        height: 54px;
        background: rgba(255, 255, 255, 0.10);
        border: 1.5px solid rgba(212, 175, 55, 0.75);
        border-radius: 10px;
        display: flex;
        align-items: center;
        justify-content: center;
    }
    .tre-title-group {
        display: flex;
        flex-direction: column;
    }
    .tre-org {
        font-size: 11px;
        letter-spacing: 0.8px;
        text-transform: uppercase;
        color: #f3d576;
        font-weight: 700;
        margin-bottom: 2px;
    }
    .tre-app-title {
        font-size: 19px;
        font-weight: 800;
        line-height: 1.2;
        color: #ffffff;
        margin: 0;
    }
    .tre-sub {
        font-size: 12px;
        color: #dce8f7;
        margin-top: 3px;
    }
    .metric-card {
        background-color: #f4f7fb;
        border-radius: 10px;
        padding: 12px;
        text-align: center;
        border: 1px solid #d5dfec;
    }
    .metric-val {
        font-size: 26px;
        font-weight: bold;
        margin: 0;
    }
    .metric-lbl {
        font-size: 13px;
        color: #4a5568;
        margin: 0;
    }
    .stButton > button, .stDownloadButton > button {
        width: 100%;
        height: 48px;
        font-weight: bold;
        border-radius: 8px;
    }
</style>
""", unsafe_allow_html=True)

DB_PATH = "inventario.db"
SENHA_RESET = "123"

# --- BANCO DE DADOS (SQLite) ---
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS bens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_num TEXT,
            patrimonio TEXT UNIQUE,
            patrimonio_num TEXT,
            descricao TEXT,
            localizacao TEXT,
            conferido INTEGER DEFAULT 0,
            data_conferencia TEXT
        )
    ''')
    conn.commit()
    conn.close()

def reiniciar_banco():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM bens")
    c.execute("DELETE FROM sqlite_sequence WHERE name='bens'")
    conn.commit()
    conn.close()

def salvar_bens(lista_bens):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM bens")
    for bem in lista_bens:
        pat_limpo = re.sub(r'\D', '', bem['patrimonio'])
        c.execute('''
            INSERT OR REPLACE INTO bens (item_num, patrimonio, patrimonio_num, descricao, localizacao, conferido, data_conferencia)
            VALUES (?, ?, ?, ?, ?, 0, NULL)
        ''', (bem['item'], bem['patrimonio'], pat_limpo, bem['descricao'], bem['localizacao']))
    conn.commit()
    conn.close()

def carregar_dados():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM bens ORDER BY CAST(item_num AS INTEGER) ASC", conn)
    conn.close()
    return df

def alternar_status(patrimonio, status_atual):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    novo_status = 0 if status_atual == 1 else 1
    data_hora = datetime.now().strftime("%d/%m/%Y %H:%M:%S") if novo_status == 1 else None
    c.execute('''
        UPDATE bens 
        SET conferido = ?, data_conferencia = ? 
        WHERE patrimonio = ?
    ''', (novo_status, data_hora, patrimonio))
    conn.commit()
    conn.close()

def marcar_conferido_direto(patrimonio):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    data_hora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    c.execute('''
        UPDATE bens 
        SET conferido = 1, data_conferencia = ? 
        WHERE patrimonio = ?
    ''', (data_hora, patrimonio))
    conn.commit()
    conn.close()

# --- GERADORES DE RELATÓRIO (HTML E PDF) ---
def gerar_relatorio_html(df):
    total = len(df)
    conf = int(df['conferido'].sum())
    falt = total - conf
    perc = (conf / total * 100) if total > 0 else 0
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    linhas_html = []
    for _, r in df.iterrows():
        status_txt = "CONFERIDO" if r['conferido'] == 1 else "PENDENTE"
        classe_status = "status-ok" if r['conferido'] == 1 else "status-pend"
        data_txt = html.escape(str(r['data_conferencia'])) if r['data_conferencia'] else "-"
        linhas_html.append(f"""
        <tr>
            <td style="text-align:center;">{html.escape(str(r['item_num']))}</td>
            <td style="font-weight:bold;">{html.escape(str(r['patrimonio']))}</td>
            <td>{html.escape(str(r['descricao']))}</td>
            <td class="{classe_status}">{status_txt}</td>
            <td style="text-align:center;">{data_txt}</td>
        </tr>
        """)

    conteudo_html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<title>Relatório de Conferência Patrimonial - TRE/PR</title>
<style>
    body {{ font-family: Arial, sans-serif; margin: 24px; color: #222; }}
    h1 {{ font-size: 20px; margin-bottom: 4px; color: #0b2d5c; }}
    .sub {{ font-size: 12px; color: #555; margin-bottom: 16px; }}
    .resumo {{ display: flex; gap: 16px; margin-bottom: 20px; }}
    .card {{ border: 1px solid #ccc; border-radius: 6px; padding: 10px 16px; background: #f8f9fa; }}
    .card strong {{ display: block; font-size: 18px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
    th {{ background-color: #0b2d5c; color: #fff; padding: 8px; text-align: left; }}
    td {{ border-bottom: 1px solid #ddd; padding: 7px 8px; vertical-align: top; }}
    tr:nth-child(even) {{ background-color: #f9f9f9; }}
    .status-ok {{ color: #1e7e34; font-weight: bold; text-align: center; }}
    .status-pend {{ color: #c82333; font-weight: bold; text-align: center; }}
    @media print {{ body {{ margin: 10px; }} }}
</style>
</head>
<body>
    <h1>TRE/PR — Relatório de Conferência Patrimonial</h1>
    <div class="sub">Gerado em: {agora}</div>
    <div class="resumo">
        <div class="card">Total de Bens<strong>{total}</strong></div>
        <div class="card">Conferidos<strong style="color:#1e7e34;">{conf} ({perc:.1f}%)</strong></div>
        <div class="card">Faltam Conferir<strong style="color:#c82333;">{falt}</strong></div>
    </div>
    <table>
        <thead>
            <tr>
                <th style="width:50px; text-align:center;">Item</th>
                <th style="width:110px;">Patrimônio</th>
                <th>Descrição do Bem</th>
                <th style="width:100px; text-align:center;">Situação</th>
                <th style="width:130px; text-align:center;">Data/Hora</th>
            </tr>
        </thead>
        <tbody>
            {''.join(linhas_html)}
        </tbody>
    </table>
</body>
</html>"""
    return conteudo_html.encode("utf-8")

def gerar_relatorio_pdf(df):
    total = len(df)
    conf = int(df['conferido'].sum())
    falt = total - conf
    perc = (conf / total * 100) if total > 0 else 0
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    def limpar_latin1(texto):
        return str(texto).encode("latin-1", "replace").decode("latin-1")

    class PDFRelatorio(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 13)
            self.cell(0, 7, limpar_latin1("TRE/PR - Relatório de Conferência Patrimonial"), new_x="LMARGIN", new_y="NEXT")
            self.set_font("Helvetica", "", 9)
            self.cell(
                0, 5,
                limpar_latin1(f"Emitido em: {agora}  |  Total: {total}  |  Conferidos: {conf} ({perc:.1f}%)  |  Faltam: {falt}"),
                new_x="LMARGIN", new_y="NEXT"
            )
            self.ln(2)
            self.set_fill_color(11, 45, 92)
            self.set_text_color(255, 255, 255)
            self.set_font("Helvetica", "B", 8)
            self.cell(14, 7, "Item", border=1, align="C", fill=True)
            self.cell(28, 7, limpar_latin1("Patrimônio"), border=1, align="C", fill=True)
            self.cell(165, 7, limpar_latin1("Descrição"), border=1, align="L", fill=True)
            self.cell(30, 7, limpar_latin1("Situação"), border=1, align="C", fill=True)
            self.cell(40, 7, "Data/Hora", border=1, align="C", fill=True, new_x="LMARGIN", new_y="NEXT")
            self.set_text_color(0, 0, 0)

        def footer(self):
            self.set_y(-12)
            self.set_font("Helvetica", "I", 8)
            self.cell(0, 8, limpar_latin1(f"Página {self.page_no()}/{{nb}}"), align="C")

    pdf = PDFRelatorio(orientation="L", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "", 8)

    for _, r in df.iterrows():
        status_txt = "CONFERIDO" if r['conferido'] == 1 else "PENDENTE"
        data_txt = str(r['data_conferencia']) if r['data_conferencia'] else "-"
        desc_curta = str(r['descricao'])[:105] + ("..." if len(str(r['descricao'])) > 105 else "")

        pdf.cell(14, 6, limpar_latin1(r['item_num']), border=1, align="C")
        pdf.cell(28, 6, limpar_latin1(r['patrimonio']), border=1, align="C")
        pdf.cell(165, 6, limpar_latin1(desc_curta), border=1, align="L")
        if r['conferido'] == 1:
            pdf.set_text_color(30, 126, 52)
        else:
            pdf.set_text_color(200, 35, 51)
        pdf.cell(30, 6, status_txt, border=1, align="C")
        pdf.set_text_color(0, 0, 0)
        pdf.cell(40, 6, limpar_latin1(data_txt), border=1, align="C", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())

# --- LEITOR DE PDF ---
def extrair_dados_pdf(arquivo_pdf):
    bens_extraidos = []
    with pdfplumber.open(arquivo_pdf) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            if tables:
                for table in tables:
                    for row in table:
                        row_clean = [cell.strip().replace('\n', ' ') if cell else '' for cell in row]
                        if len(row_clean) >= 6 and row_clean[0].isdigit() and re.match(r'^[R]?\d{5,10}$', row_clean[1]):
                            itens = row_clean[0].split()
                            pats = row_clean[1].split()
                            
                            if len(itens) == 1 and len(pats) == 1:
                                bens_extraidos.append({
                                    'item': itens[0],
                                    'patrimonio': pats[0],
                                    'descricao': row_clean[3],
                                    'localizacao': row_clean[5] if len(row_clean) > 5 else ''
                                })
                            else:
                                desc_geral = row_clean[3]
                                loc_geral = row_clean[5] if len(row_clean) > 5 else ''
                                for idx, p in enumerate(pats):
                                    it = itens[idx] if idx < len(itens) else str(len(bens_extraidos)+1)
                                    bens_extraidos.append({
                                        'item': it,
                                        'patrimonio': p,
                                        'descricao': desc_geral,
                                        'localizacao': loc_geral
                                    })

    if not bens_extraidos:
        with pdfplumber.open(arquivo_pdf) as pdf:
            for page in pdf.pages:
                linhas = page.extract_text().split('\n')
                bem_atual = None
                for linha in linhas:
                    match = re.match(r'^(\d{1,4})\s+([R]?\d{7,9})\s+(.+)', linha)
                    if match:
                        if bem_atual:
                            bens_extraidos.append(bem_atual)
                        bem_atual = {
                            'item': match.group(1),
                            'patrimonio': match.group(2),
                            'descricao': match.group(3),
                            'localizacao': 'FÓRUM ELEITORAL'
                        }
                    elif bem_atual and not any(k in linha for k in ['Tribunal Regional', 'Página', 'PA0195', 'Item |', 'Total por']):
                        bem_atual['descricao'] += " " + linha.strip()
                if bem_atual:
                    bens_extraidos.append(bem_atual)

    vistos = set()
    unicos = []
    for b in bens_extraidos:
        if b['patrimonio'] not in vistos:
            vistos.add(b['patrimonio'])
            unicos.append(b)
            
    return unicos

# --- PROCESSAMENTO DE IMAGEM (CÓDIGO DE BARRAS + OCR DE NÚMEROS) ---
def analisar_imagem_plaqueta(imagem_pil, df_bens):
    resultado = {
        "barcode": None,
        "ocr_candidatos": [],
        "match_automatico": None
    }

    codigos = decode(imagem_pil)
    if codigos:
        codigo_bruto = codigos[0].data.decode('utf-8').strip().upper()
        resultado["barcode"] = codigo_bruto
        resultado["match_automatico"] = codigo_bruto
        return resultado

    img_gray = ImageOps.grayscale(imagem_pil)
    img_contrast = ImageEnhance.Contrast(img_gray).enhance(2.0)

    config_ocr = r'--oem 3 --psm 6 -c tessedit_char_whitelist=R0123456789'
    texto_ocr = pytesseract.image_to_string(img_contrast, config=config_ocr)

    candidatos = re.findall(r'[R]?\d{4,10}', texto_ocr.upper())
    candidatos_unicos = list(dict.fromkeys(candidatos))
    resultado["ocr_candidatos"] = candidatos_unicos

    patrimonios_cadastrados = set(df_bens['patrimonio'].str.upper())
    for cand in candidatos_unicos:
        if cand in patrimonios_cadastrados:
            resultado["match_automatico"] = cand
            break
        cand_zeros = cand.zfill(8)
        if cand_zeros in patrimonios_cadastrados:
            resultado["match_automatico"] = cand_zeros
            break

    return resultado

# --- INICIALIZAÇÃO ---
init_db()
df_bens = carregar_dados()

if "filtro_selecionado_ocr" not in st.session_state:
    st.session_state.filtro_selecionado_ocr = ""
if "confirmar_reset" not in st.session_state:
    st.session_state.confirmar_reset = False

# --- CABEÇALHO INSTITUCIONAL TRE-PR ---
st.markdown("""
<div class="tre-header">
    <div class="tre-emblem" aria-hidden="true">
        <svg width="36" height="36" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M32 4L54 13V30C54 44.5 44.6 55.8 32 60C19.4 55.8 10 44.5 10 30V13L32 4Z" fill="#082042" stroke="#F3D576" stroke-width="3"/>
            <path d="M32 12L46 18V30C46 40.2 39.8 48.6 32 52C24.2 48.6 18 40.2 18 30V18L32 12Z" fill="#174E93" stroke="#FFFFFF" stroke-width="1.5"/>
            <path d="M22 25H42M32 25V43M26 43H38" stroke="#F3D576" stroke-width="3.2" stroke-linecap="round"/>
            <circle cx="32" cy="19" r="3" fill="#FFFFFF"/>
        </svg>
    </div>
    <div class="tre-title-group">
        <span class="tre-org">Tribunal Regional Eleitoral do Paraná • TRE/PR</span>
        <h1 class="tre-app-title">Conferência de Patrimônio</h1>
        <span class="tre-sub">128ª Zona Eleitoral • Alto Piquiri/PR • U.G. 070019</span>
    </div>
</div>
""", unsafe_allow_html=True)

# --- MENU DE UPLOAD, EXPORTAÇÃO E RESET ---
with st.expander("📂 Carregar PDF / Exportar / Reiniciar", expanded=(len(df_bens) == 0)):
    uploaded_file = st.file_uploader("Selecione o relatório patrimonial (PDF)", type=["pdf"])
    if uploaded_file is not None:
        if st.button("Importar Dados do PDF"):
            with st.spinner("Lendo PDF e extraindo patrimônios..."):
                dados = extrair_dados_pdf(uploaded_file)
                if dados:
                    salvar_bens(dados)
                    st.session_state.filtro_selecionado_ocr = ""
                    st.session_state.confirmar_reset = False
                    st.success(f"{len(dados)} bens importados com sucesso!")
                    st.rerun()
                else:
                    st.error("Não foi possível identificar os itens no PDF. Verifique o formato.")

    if len(df_bens) > 0:
        st.divider()
        st.markdown("### 📥 Exportar Relatório Conferido")
        data_arq = datetime.now().strftime('%Y%m%d_%H%M')

        csv_bytes = df_bens[['item_num', 'patrimonio', 'descricao', 'conferido', 'data_conferencia']].to_csv(index=False, sep=';').encode('utf-8-sig')
        pdf_bytes = gerar_relatorio_pdf(df_bens)
        html_bytes = gerar_relatorio_html(df_bens)

        col_exp1, col_exp2, col_exp3 = st.columns(3)
        with col_exp1:
            st.download_button(
                label="📊 CSV / Excel",
                data=csv_bytes,
                file_name=f"conferencia_{data_arq}.csv",
                mime="text/csv"
            )
        with col_exp2:
            st.download_button(
                label="📄 PDF",
                data=pdf_bytes,
                file_name=f"conferencia_{data_arq}.pdf",
                mime="application/pdf"
            )
        with col_exp3:
            st.download_button(
                label="🌐 HTML",
                data=html_bytes,
                file_name=f"conferencia_{data_arq}.html",
                mime="text/html"
            )

        st.divider()
        st.markdown("### ⚠️ Reiniciar Banco de Dados")
        if st.button("🗑️ Reiniciar Banco de Dados e Limpar Tudo"):
            st.session_state.confirmar_reset = True

        if st.session_state.confirmar_reset:
            st.warning(
                "**ATENÇÃO:** Todos os dados do banco de dados, incluindo os itens carregados e o "
                "andamento de toda a conferência, **serão perdidos permanentemente**. "
                "Para confirmar a limpeza total e deixar o sistema pronto para um novo PDF, digite a senha de reset."
            )
            senha_digitada = st.text_input(
                "Digite a senha de reset:",
                type="password",
                key="input_senha_reset"
            )
            col_conf, col_canc = st.columns(2)
            with col_conf:
                if st.button("✅ Confirmar Reset", type="primary"):
                    if senha_digitada == SENHA_RESET:
                        reiniciar_banco()
                        st.session_state.filtro_selecionado_ocr = ""
                        st.session_state.confirmar_reset = False
                        st.success("Banco de dados reiniciado com sucesso. Sistema pronto para um novo PDF.")
                        st.rerun()
                    else:
                        st.error("Senha de reset incorreta. A limpeza não foi executada.")
            with col_canc:
                if st.button("❌ Cancelar"):
                    st.session_state.confirmar_reset = False
                    st.rerun()

if len(df_bens) == 0:
    st.info("👆 Faça o upload do arquivo PDF acima para iniciar a conferência.")
    st.stop()

# --- CONTADORES EM TEMPO REAL ---
total_itens = len(df_bens)
conferidos = int(df_bens['conferido'].sum())
faltam = total_itens - conferidos
percentual = (conferidos / total_itens) * 100 if total_itens > 0 else 0

col1, col2, col3 = st.columns(3)
with col1:
    st.markdown(f"""
    <div class="metric-card">
        <p class="metric-lbl">TOTAL</p>
        <p class="metric-val" style="color: #0b2d5c;">{total_itens}</p>
    </div>
    """, unsafe_allow_html=True)
with col2:
    st.markdown(f"""
    <div class="metric-card">
        <p class="metric-lbl">CONFERIDOS</p>
        <p class="metric-val" style="color: #1e7e34;">{conferidos}</p>
    </div>
    """, unsafe_allow_html=True)
with col3:
    st.markdown(f"""
    <div class="metric-card">
        <p class="metric-lbl">FALTAM</p>
        <p class="metric-val" style="color: #c82333;">{faltam}</p>
    </div>
    """, unsafe_allow_html=True)

st.progress(percentual / 100)
st.caption(f"Progresso geral: **{percentual:.1f}%** concluído")

st.divider()

# --- ÁREA DE BUSCA (DIGITAÇÃO + CÂMERA BARCODE / NÚMEROS OCR) ---
tab_busca, tab_camera = st.tabs(["🔎 Digitar Patrimônio", "📷 Foto (Código ou Números)"])

codigo_lido_camera = None

with tab_camera:
    st.write("Tire uma foto da plaqueta (lê **código de barras** ou **números impressos**):")
    foto_codigo = st.camera_input("Fotografar etiqueta", label_visibility="collapsed")
    
    if foto_codigo is not None:
        img = Image.open(foto_codigo)
        with st.spinner("Analisando código de barras e números na imagem..."):
            analise = analisar_imagem_plaqueta(img, df_bens)

        if analise["barcode"]:
            st.success(f"📊 Código de barras detectado: **{analise['barcode']}**")
            codigo_lido_camera = analise["barcode"]
        elif analise["match_automatico"]:
            st.success(f"🔢 Número identificado na foto: **{analise['match_automatico']}**")
            codigo_lido_camera = analise["match_automatico"]
        elif analise["ocr_candidatos"]:
            st.info("Números detectados na foto (toque no número correto para buscar):")
            cols_ocr = st.columns(min(len(analise["ocr_candidatos"]), 3))
            for idx, num_cand in enumerate(analise["ocr_candidatos"][:6]):
                with cols_ocr[idx % 3]:
                    if st.button(f"🔍 {num_cand}", key=f"ocr_btn_{idx}_{num_cand}"):
                        st.session_state.filtro_selecionado_ocr = num_cand
            if st.session_state.filtro_selecionado_ocr:
                codigo_lido_camera = st.session_state.filtro_selecionado_ocr
        else:
            st.warning("Não foi possível ler o código nem os números. Tente aproximar a câmera e focar bem na plaqueta.")

with tab_busca:
    termo_busca = st.text_input(
        "Digite o patrimônio completo ou os últimos dígitos:",
        placeholder="Ex: 2608 ou R00831045",
        key="input_busca"
    ).strip().upper()
    if termo_busca:
        st.session_state.filtro_selecionado_ocr = ""

# Define qual termo será usado no filtro
filtro_ativo = codigo_lido_camera.upper() if codigo_lido_camera else termo_busca

# Filtro de status
filtro_status = st.radio(
    "Exibir:",
    ["Todos", "Faltam Conferir", "Já Conferidos"],
    horizontal=True
)

# --- APLICAÇÃO DOS FILTROS ---
df_filtrado = df_bens.copy()

if filtro_status == "Faltam Conferir":
    df_filtrado = df_filtrado[df_filtrado['conferido'] == 0]
elif filtro_status == "Já Conferidos":
    df_filtrado = df_filtrado[df_filtrado['conferido'] == 1]

if filtro_ativo:
    filtro_sem_zeros = filtro_ativo.lstrip('0')
    
    condicao = (
        df_filtrado['patrimonio'].str.contains(filtro_ativo, na=False) |
        df_filtrado['patrimonio'].str.endswith(filtro_ativo, na=False) |
        (df_filtrado['patrimonio_num'].str.endswith(filtro_sem_zeros, na=False) if filtro_sem_zeros else False) |
        df_filtrado['descricao'].str.contains(filtro_ativo, case=False, na=False)
    )
    df_filtrado = df_filtrado[condicao]

# --- EXIBIÇÃO DOS RESULTADOS E CHECKLIST ---
st.subheader(f"Itens encontrados ({len(df_filtrado)})")

if len(df_filtrado) == 0:
    st.warning("Nenhum patrimônio encontrado com esse critério.")
else:
    if codigo_lido_camera and len(df_filtrado) == 1:
        item_unico = df_filtrado.iloc[0]
        if item_unico['conferido'] == 0:
            if st.button(f"✅ CONFIRMAR LEITURA: {item_unico['patrimonio']}", type="primary"):
                marcar_conferido_direto(item_unico['patrimonio'])
                st.session_state.filtro_selecionado_ocr = ""
                st.toast(f"Patrimônio {item_unico['patrimonio']} conferido!")
                st.rerun()

    for _, row in df_filtrado.head(50).iterrows():
        status_icon = "✅" if row['conferido'] == 1 else "⏳"
        cor_borda = "#1e7e34" if row['conferido'] == 1 else "#d4af37"
        
        with st.container():
            st.markdown(f"""
            <div style="border-left: 5px solid {cor_borda}; padding-left: 10px; margin-bottom: 5px;">
                <strong>{status_icon} Patrimônio: {row['patrimonio']}</strong> (Item #{row['item_num']})<br>
                <span style="font-size: 14px;">{row['descricao']}</span><br>
                <span style="font-size: 12px; color: #666;">📍 {row['localizacao'][:65]}...</span>
            </div>
            """, unsafe_allow_html=True)
            
            if row['conferido'] == 1:
                st.caption(f"Conferido em: {row['data_conferencia']}")
                if st.button("Desmarcar", key=f"btn_{row['patrimonio']}"):
                    alternar_status(row['patrimonio'], 1)
                    st.rerun()
            else:
                if st.button("☑️ Marcar como Conferido", key=f"btn_{row['patrimonio']}", type="primary"):
                    alternar_status(row['patrimonio'], 0)
                    st.rerun()
            st.markdown("<hr style='margin: 8px 0;'>", unsafe_allow_html=True)

    if len(df_filtrado) > 50:
        st.info(f"Mostrando os primeiros 50 de {len(df_filtrado)} itens. Digite os últimos dígitos do patrimônio para filtrar.")