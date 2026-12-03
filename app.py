import streamlit as st
import pdfplumber
import pandas as pd
import sqlite3
import re
from datetime import datetime
from PIL import Image, ImageOps, ImageEnhance
from pyzbar.pyzbar import decode
import pytesseract

# Configuração da página otimizada para celular
st.set_page_config(
    page_title="Conferência Patrimonial",
    page_icon="📋",
    layout="centered",
    initial_sidebar_state="collapsed"
)

# CSS customizado para botões grandes e visualização clara no celular
st.markdown("""
<style>
    .metric-card {
        background-color: #f0f2f6;
        border-radius: 10px;
        padding: 12px;
        text-align: center;
        border: 1px solid #dce1e8;
    }
    .metric-val {
        font-size: 26px;
        font-weight: bold;
        margin: 0;
    }
    .metric-lbl {
        font-size: 13px;
        color: #555;
        margin: 0;
    }
    .stButton > button {
        width: 100%;
        height: 48px;
        font-weight: bold;
        border-radius: 8px;
    }
</style>
""", unsafe_allow_html=True)

DB_PATH = "inventario.db"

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

    # 1. Tenta ler Código de Barras primeiro
    codigos = decode(imagem_pil)
    if codigos:
        codigo_bruto = codigos[0].data.decode('utf-8').strip().upper()
        resultado["barcode"] = codigo_bruto
        resultado["match_automatico"] = codigo_bruto
        return resultado

    # 2. Se não achou código de barras, aplica OCR para ler números impressos
    # Converte para escala de cinza e aumenta contraste para melhorar leitura da plaqueta
    img_gray = ImageOps.grayscale(imagem_pil)
    img_contrast = ImageEnhance.Contrast(img_gray).enhance(2.0)

    # Restringe o OCR apenas para dígitos e a letra 'R' (padrão TRE/PR como R00831045)
    config_ocr = r'--oem 3 --psm 6 -c tessedit_char_whitelist=R0123456789'
    texto_ocr = pytesseract.image_to_string(img_contrast, config=config_ocr)

    # Extrai sequências de 4 a 10 caracteres (ex: R00831045, 00094842 ou últimos dígitos)
    candidatos = re.findall(r'[R]?\d{4,10}', texto_ocr.upper())
    # Remove duplicados mantendo ordem
    candidatos_unicos = list(dict.fromkeys(candidatos))
    resultado["ocr_candidatos"] = candidatos_unicos

    # Verifica se algum número lido na foto bate exatamente com algum patrimônio do PDF
    patrimonios_cadastrados = set(df_bens['patrimonio'].str.upper())
    for cand in candidatos_unicos:
        if cand in patrimonios_cadastrados:
            resultado["match_automatico"] = cand
            break
        # Testa também completando zeros à esquerda até 8 dígitos (ex: 94842 -> 00094842)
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

st.title("📋 Conferência de Patrimônio")

# --- MENU DE UPLOAD E EXPORTAÇÃO ---
with st.expander("📂 Carregar / Trocar Relatório PDF", expanded=(len(df_bens) == 0)):
    uploaded_file = st.file_uploader("Selecione o relatório patrimonial (PDF)", type=["pdf"])
    if uploaded_file is not None:
        if st.button("Importar Dados do PDF"):
            with st.spinner("Lendo PDF e extraindo patrimônios..."):
                dados = extrair_dados_pdf(uploaded_file)
                if dados:
                    salvar_bens(dados)
                    st.session_state.filtro_selecionado_ocr = ""
                    st.success(f"{len(dados)} bens importados com sucesso!")
                    st.rerun()
                else:
                    st.error("Não foi possível identificar os itens no PDF. Verifique o formato.")

    if len(df_bens) > 0:
        csv = df_bens[['item_num', 'patrimonio', 'descricao', 'conferido', 'data_conferencia']].to_csv(index=False, sep=';').encode('utf-8-sig')
        st.download_button(
            label="📥 Baixar Relatório Conferido (CSV/Excel)",
            data=csv,
            file_name=f"conferencia_patrimonio_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv"
        )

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
        <p class="metric-val" style="color: #1f77b4;">{total_itens}</p>
    </div>
    """, unsafe_allow_html=True)
with col2:
    st.markdown(f"""
    <div class="metric-card">
        <p class="metric-lbl">CONFERIDOS</p>
        <p class="metric-val" style="color: #2ca02c;">{conferidos}</p>
    </div>
    """, unsafe_allow_html=True)
with col3:
    st.markdown(f"""
    <div class="metric-card">
        <p class="metric-lbl">FALTAM</p>
        <p class="metric-val" style="color: #d62728;">{faltam}</p>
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
    # Botão rápido de confirmação se a foto isolou exatamente 1 item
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
        cor_borda = "#2ca02c" if row['conferido'] == 1 else "#ffa500"
        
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
