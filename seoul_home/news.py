"""Build a neighborhood treemap from article excerpts pasted from Daum News."""

from collections import Counter
import re
import unicodedata
from urllib.parse import urlencode

import plotly.graph_objects as go
import streamlit as st

STOPWORDS = frozenset("""
    가상 관련 기자 기사 뉴스 대한 대해 동안 따른 또한 때문에 밝혔다 밝혔다고 사진 서울 서울시
    이번 이후 있는 있다 위해 지난 최근 통해 함께 현재 해당 했다 하는 하고 하면
""".split())
PARTICLES = ('에서는','에게서','으로는','으로','에서','에게','까지','부터','에는','처럼',
             '은','는','이','가','을','를','의','에','도','와','과','로')


def article_keywords(pasted, excluded):
    excerpts = dict.fromkeys(
        ' '.join(line.split()) for line in unicodedata.normalize('NFKC',pasted).splitlines() if line.strip()
    )
    exclude = STOPWORDS | set(re.findall(r'[가-힣]+',unicodedata.normalize('NFKC',excluded)))
    # Combine a particle variant only if the stem also appears. Keep intact words such as 교통비.
    token_sets = [set(re.findall(r'[가-힣]{2,}',line)) for line in excerpts]
    vocabulary = exclude.union(*token_sets)
    counts = Counter()
    for tokens in token_sets:
        words = set()
        for token in tokens:
            if token in exclude:
                continue
            stem = next((token[:-len(particle)] for particle in PARTICLES
                         if token.endswith(particle) and token[:-len(particle)] in vocabulary),token)
            if stem not in exclude:
                words.add(stem)
        counts.update(words)
    return len(excerpts),sorted(counts.items(),key=lambda item:(-item[1],item[0]))[:24]


def render_news_treemap(code,gu,dong,*,demo):
    with st.container(border=True,key='neighborhood_news'):
        st.subheader('동네 뉴스 트리맵')
        query = f'{gu} {dong}'
        if not demo:
            url = 'https://search.daum.net/search?'+urlencode({'w':'news','q':f'서울 {query}'})
            st.link_button(f'다음 뉴스에서 {query} 검색',url)
        st.caption('다음 뉴스에서 기사 제목과 요약을 복사해 붙여넣으세요. 기사 한 건은 한 줄에 입력합니다.')
        with st.form(f'news_form_{code}'):
            pasted = st.text_area('기사 제목·요약',placeholder='기사 제목 | 기사 요약',height=115,max_chars=20000,
                                  key=f'news_excerpts_{code}')
            submitted = st.form_submit_button('트리맵 만들기')
        results = st.session_state.setdefault('news_keyword_results',{})
        if submitted:
            results[code] = article_keywords(pasted,query)
        if code not in results:
            return
        article_count,keywords = results[code]
        if not keywords:
            st.info('표시할 단어가 없습니다. 기사 제목과 요약을 입력해 주세요.')
            return
        labels,counts = zip(*keywords)
        figure = go.Figure(go.Treemap(
            labels=labels,parents=['']*len(labels),values=counts,
            texttemplate='%{label}<br>%{value}건',hovertemplate='%{label} · 기사 %{value}건<extra></extra>',
            marker={'colors':counts,'colorscale':'Greens','line':{'width':2,'color':'#f5f7f0'}},
            tiling={'pad':3},textfont={'size':15},
        ))
        figure.update_layout(height=365,margin={'l':0,'r':0,'t':10,'b':0})
        st.plotly_chart(figure,width='stretch',key=f'news_treemap_{code}',config={'displayModeBar':False})
        st.caption(f'입력한 기사 {article_count}건 기준입니다. 더 많은 기사에 나온 단어일수록 칸이 커집니다.')
