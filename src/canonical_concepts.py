"""Gera um glossário público a partir das resoluções finais, sem notas privadas."""

import csv
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


DESCRIPTIONS = {
    "annotation.criticism_label": "Rótulo analítico que indica classificação de crítica atribuída ao conteúdo.",
    "annotation.discourse_tone": "Rótulo analítico do tom discursivo atribuído ao conteúdo.",
    "annotation.engagement_view_score": "Pontuação analítica derivada de engajamento em relação a visualizações.",
    "annotation.facebook_engagement_metric": "Métrica analítica derivada denominada engajamento Facebook na fonte.",
    "annotation.overperformance_score": "Pontuação analítica de desempenho relativo fornecida pela fonte.",
    "annotation.sentiment": "Rótulo analítico de sentimento atribuído ao conteúdo.",
    "author.created_at": "Data e hora de criação da conta do autor.",
    "author.description": "Texto descritivo ou biografia do perfil do autor.",
    "author.display_name": "Nome público de exibição do autor do conteúdo.",
    "author.external_id": "Identificador externo da conta autora na plataforma de origem.",
    "author.followers_count": "Quantidade de seguidores da conta autora.",
    "author.followers_count_at_posting": "Quantidade de seguidores da conta autora no momento da publicação.",
    "author.following_count": "Quantidade de contas seguidas pela conta autora.",
    "author.language": "Idioma declarado ou associado ao perfil do autor.",
    "author.likes_count_at_posting": "Quantidade de curtidas da conta ou página no momento da publicação.",
    "author.likes_given_count": "Quantidade acumulada de conteúdos marcados como favoritos ou curtidos pela conta autora.",
    "author.listed_count": "Quantidade de listas que incluem a conta autora.",
    "author.location": "Localização textual declarada no perfil do autor.",
    "author.posts_count": "Quantidade acumulada de publicações da conta autora.",
    "author.privacy": "Indicador de que o perfil do autor é privado.",
    "author.profile_image_url": "URL da imagem de perfil da conta autora.",
    "author.profile_url": "URL pública do perfil da conta autora.",
    "author.timezone": "Fuso horário declarado ou associado ao perfil do autor.",
    "author.total_likes_received": "Quantidade acumulada de curtidas recebidas pelo autor em seu conteúdo.",
    "author.username": "Identificador textual público ou handle da conta autora.",
    "author.verified": "Indicador de verificação da conta autora.",
    "author.video_count": "Quantidade acumulada de vídeos publicados pela conta autora.",
    "comment.author.display_name": "Nome público de exibição do autor do comentário.",
    "comment.author.profile_url": "URL pública do perfil do autor do comentário.",
    "comment.author.username": "Identificador textual público do autor do comentário.",
    "comment.embedded_preview": "Prévia ou amostra de comentários incorporada ao registro de conteúdo.",
    "comment.external_id": "Identificador externo do comentário na plataforma de origem.",
    "comment.published_at": "Data e hora de publicação do comentário.",
    "comment.text": "Corpo textual do comentário.",
    "comment.url": "URL pública do comentário.",
    "commercial.sponsorship": "Metadados que descrevem patrocínio ou parceria comercial associados ao conteúdo.",
    "container.audience_count": "Quantidade de seguidores ou inscritos do canal, página ou grupo que contém o conteúdo.",
    "container.category": "Categoria declarada do canal, página ou grupo.",
    "container.country": "País administrativo associado ao canal, página ou grupo.",
    "container.created_at": "Data e hora de criação do canal, página ou grupo.",
    "container.description": "Descrição textual do canal, página ou grupo.",
    "container.id": "Identificador externo do canal, página ou grupo.",
    "container.name": "Nome público de exibição do canal, página ou grupo.",
    "container.username": "Identificador textual público do canal, página ou grupo.",
    "content.author.username": "Identificador textual do autor no papel específico de autor do post.",
    "content.description": "Descrição editorial do conteúdo, distinta do título e do corpo principal quando ambos existem.",
    "content.external_id": "Identificador externo do conteúdo na plataforma de origem.",
    "content.external_link_url": "URL externa de destino ou do item anexado ao conteúdo.",
    "content.hashtags": "Conjunto de hashtags extraídas ou associadas ao conteúdo.",
    "content.language": "Idioma detectado ou declarado para o conteúdo.",
    "content.link_attachment_metadata": "Metadados estruturados de um link anexado ao conteúdo.",
    "content.modified_at": "Data e hora da última edição conhecida do conteúdo.",
    "content.platform_url": "URL ou referência do conteúdo dentro da plataforma de origem.",
    "content.published_at": "Data e hora de publicação do conteúdo.",
    "content.source_client": "Aplicativo ou cliente usado para publicar o conteúdo.",
    "content.tags": "Conjunto de tags ou palavras-chave editoriais atribuídas ao conteúdo.",
    "content.terms": "Conjunto de termos associados ao conteúdo cuja origem exata ainda não foi determinada.",
    "content.text": "Corpo textual principal ou legenda do conteúdo.",
    "content.title": "Título editorial do conteúdo.",
    "content.type": "Categoria geral do conteúdo conforme a taxonomia observada na fonte.",
    "content.url": "URL pública permanente do conteúdo na plataforma de origem.",
    "content.urls": "Conjunto de URLs extraídas do conteúdo.",
    "engagement.comment_count": "Quantidade de comentários associados ao conteúdo.",
    "engagement.favorite_count": "Quantidade de marcações como favorito recebidas pelo conteúdo.",
    "engagement.like_count": "Quantidade de curtidas recebidas pelo conteúdo.",
    "engagement.metrics_refreshed_at": "Data e hora da última atualização das métricas de engajamento.",
    "engagement.reaction_breakdown": "Contagens de reações ao conteúdo discriminadas por tipo de reação.",
    "engagement.reply_count": "Quantidade de respostas associadas ao conteúdo ou comentário.",
    "engagement.repost_count": "Quantidade de republicações ou compartilhamentos equivalentes ao repost.",
    "engagement.share_count": "Quantidade de compartilhamentos recebidos pelo conteúdo.",
    "engagement.total_interactions": "Quantidade total de interações calculada pela fonte para o conteúdo.",
    "engagement.view_count": "Quantidade de visualizações recebidas pelo conteúdo.",
    "geo.coordinates": "Representação estruturada de coordenadas ou limites geográficos associados ao conteúdo.",
    "geo.country_code": "Código padronizado do país associado ao conteúdo.",
    "geo.country_name": "Nome do país associado ao conteúdo.",
    "geo.place_name": "Nome textual de lugar associado ao conteúdo.",
    "geo.place_object": "Objeto estruturado que descreve um lugar associado ao conteúdo.",
    "media.alt_text": "Texto alternativo ou descrição de acessibilidade da mídia.",
    "media.attachment.description": "Descrição ou resumo de link, anexo ou conteúdo compartilhado, distinto do texto principal.",
    "media.attachments": "Coleção de anexos de mídia associados ao conteúdo.",
    "media.audio_id": "Identificador externo da faixa ou do áudio associado ao conteúdo.",
    "media.audio_metadata": "Metadados estruturados do áudio associado ao conteúdo.",
    "media.audio_title": "Título textual da faixa ou do áudio associado ao conteúdo.",
    "media.audio_url": "URL do áudio associado ao conteúdo.",
    "media.description": "Descrição textual da mídia associada ao conteúdo.",
    "media.dimensions": "Dimensões espaciais da mídia.",
    "media.duration_seconds": "Duração normalizada da mídia em segundos.",
    "media.effects": "Efeitos audiovisuais associados à mídia.",
    "media.image_count": "Quantidade de imagens associadas ao conteúdo.",
    "media.image_url": "URL de uma imagem principal ou de prévia associada ao conteúdo.",
    "media.images": "Coleção de imagens associadas ao conteúdo.",
    "media.mime_type": "Tipo MIME declarado para a mídia.",
    "media.thumbnail_metadata": "Miniatura ou conjunto de metadados de miniatura da mídia.",
    "media.title": "Título da mídia associada ao conteúdo.",
    "media.type": "Categoria da mídia associada ao conteúdo.",
    "media.url": "URL de um item de mídia associado ao conteúdo.",
    "media.video_category_id": "Identificador externo da categoria atribuída ao vídeo.",
    "media.video_definition": "Classificação de definição ou qualidade do vídeo.",
    "media.video_id": "Identificador externo do vídeo associado ao conteúdo.",
    "media.video_url": "URL do vídeo associado ao conteúdo.",
    "media.videos": "Coleção de vídeos associados ao conteúdo.",
    "provenance.collection_input": "Entrada usada para localizar ou selecionar registros durante a coleta.",
    "provenance.export_origin_marker": "Marcador técnico de origem ou autoria emitido pelo mecanismo de exportação.",
    "provenance.exporter_view_label": "Rótulo de navegação emitido pelo exportador para visualizar o registro de origem.",
    "provenance.ingestion_error": "Mensagem de erro produzida durante coleta ou ingestão.",
    "provenance.ingestion_error_code": "Código de erro produzido durante coleta ou ingestão.",
    "provenance.ingestion_warning": "Mensagem de advertência produzida durante coleta ou ingestão.",
    "provenance.ingestion_warning_code": "Código de advertência produzido durante coleta ou ingestão.",
    "relation.actor_reference_id": "Identificador de outro ator referenciado diretamente pelo conteúdo.",
    "relation.coauthor": "Conjunto de coautores associados ao conteúdo.",
    "relation.forward.origin_author_id": "Identificador do autor de origem de um encaminhamento.",
    "relation.forward.origin_container_id": "Identificador do canal ou conversa de origem de um encaminhamento.",
    "relation.mention.author": "Conjunto de autores mencionados ou marcados no conteúdo.",
    "relation.mention.author_id": "Conjunto de identificadores externos de autores mencionados.",
    "relation.quote.author": "Identificador textual do autor do conteúdo citado.",
    "relation.quote.author_id": "Identificador externo do autor do conteúdo citado.",
    "relation.quote.source_client": "Aplicativo ou cliente usado para publicar o conteúdo citado.",
    "relation.quote.target_id": "Identificador externo do conteúdo citado.",
    "relation.quote.text": "Corpo textual do conteúdo citado.",
    "relation.quote.timestamp": "Data e hora de publicação do conteúdo citado.",
    "relation.reply.author_id": "Identificador externo do autor ao qual a resposta se dirige.",
    "relation.reply.author_username": "Identificador textual do autor ao qual a resposta se dirige.",
    "relation.reply.target_id": "Identificador externo do conteúdo ou comentário respondido.",
    "relation.repost.author": "Identificador textual do autor do conteúdo republicado.",
    "relation.repost.author_id": "Identificador externo do autor do conteúdo republicado.",
    "relation.repost.is_repost": "Indicador de que o conteúdo é uma republicação.",
    "relation.repost.source_client": "Aplicativo ou cliente associado ao conteúdo republicado.",
    "relation.repost.target_id": "Identificador externo do conteúdo republicado.",
    "relation.repost.text": "Corpo textual do conteúdo republicado.",
    "relation.repost.timestamp": "Data e hora de publicação do conteúdo republicado.",
    "relation.via_bot_id": "Identificador do bot por meio do qual o conteúdo foi publicado ou encaminhado.",
}

PLATFORM_DESCRIPTIONS = {
    "platform.facebook.video_is_owned": "Indicador do Facebook de que o vídeo pertence à entidade que publicou o conteúdo.",
    "platform.instagram.like_and_view_counts_disabled": "Indicador do Instagram de ocultação ou desativação das contagens de curtidas e visualizações.",
    "platform.instagram.product_type": "Tipo de produto de conteúdo definido pela taxonomia do Instagram.",
    "platform.meta.author.account_type": "Tipo de conta do autor segundo a taxonomia das fontes Meta.",
    "platform.meta.surface_type": "Tipo de superfície de publicação segundo a taxonomia das fontes Meta.",
    "platform.meta.video_share_status": "Estado de compartilhamento de vídeo segundo a taxonomia das fontes Meta.",
    "platform.tiktok.is_stem_verified": "Indicador TikTok de verificação STEM associado ao conteúdo.",
    "platform.tiktok.video_label": "Rótulo de vídeo definido pela taxonomia do TikTok.",
    "platform.twitter.author.is_protected": "Indicador de que a conta autora é protegida no Twitter/X.",
    "platform.twitter.author.uses_default_layout": "Indicador de uso do layout padrão pelo perfil no Twitter/X.",
    "platform.youtube.licensedcontent": "Indicador do YouTube de conteúdo licenciado.",
    "platform.youtube.live_broadcast_status": "Estado da transmissão ao vivo segundo a taxonomia do YouTube.",
    "platform.youtube.livebroadcastcontent": "Classificação de conteúdo de transmissão ao vivo fornecida pelo YouTube.",
}
DESCRIPTIONS.update(PLATFORM_DESCRIPTIONS)


def logical_type(concept: str) -> str:
    if concept == "media.images":
        return "array[object]"
    if concept == "media.videos":
        return "array[string]"
    if concept == "media.attachments":
        return "array[object]"
    if concept in {
        "media.audio_metadata",
        "geo.coordinates",
        "geo.place_object",
        "content.link_attachment_metadata",
        "commercial.sponsorship",
        "engagement.reaction_breakdown",
        "media.dimensions",
        "media.effects",
        "media.thumbnail_metadata",
        "comment.embedded_preview",
    }:
        return "object"
    if concept in {
        "content.hashtags",
        "content.tags",
        "content.terms",
        "content.urls",
        "relation.mention.author",
        "relation.mention.author_id",
        "relation.coauthor",
    }:
        return "array[string]"
    if (
        concept.endswith("_at")
        or concept.endswith(".timestamp")
        or concept.endswith(".created_at")
        or concept.endswith(".modified_at")
        or concept.endswith(".published_at")
        or concept == "engagement.metrics_refreshed_at"
    ):
        return "datetime"
    if concept in {
        "author.followers_count_at_posting",
        "author.likes_count_at_posting",
        "author.total_likes_received",
        "engagement.total_interactions",
    }:
        return "integer"
    if (
        concept.endswith("_count")
        or concept.endswith("_seconds")
        or concept.endswith("_metric")
        or concept.endswith("_score")
    ):
        return "float" if concept.startswith("annotation.") else "integer"
    if (
        concept.endswith(".privacy")
        or concept.endswith(".verified")
        or ".is_" in concept
        or concept.endswith("_disabled")
        or concept.endswith("licensedcontent")
        or concept.endswith("uses_default_layout")
        or concept == "platform.facebook.video_is_owned"
    ):
        return "boolean"
    if concept.endswith("_url") or concept.endswith(".url") or concept.endswith(".urls"):
        return "url"
    if concept.endswith("_id") or concept.endswith(".id") or concept.endswith(".external_id"):
        return "identifier"
    return "string"


MULTIPLE = {
    "content.hashtags",
    "content.tags",
    "content.terms",
    "content.urls",
    "media.attachments",
    "media.images",
    "media.videos",
    "relation.coauthor",
    "relation.mention.author",
    "relation.mention.author_id",
}
CONTEXT_DEPENDENT = {
    "media.thumbnail_metadata",
    "media.url",
    "content.link_attachment_metadata",
    "geo.coordinates",
    "comment.embedded_preview",
}


def cardinality(concept: str) -> str:
    if concept in MULTIPLE:
        return "multiple"
    if concept in CONTEXT_DEPENDENT:
        return "context_dependent"
    return "single"


def family(concept: str) -> str:
    return "platform_specific" if concept.startswith("platform.") else concept.split(".", 1)[0]


def platform_specific(concept: str) -> str:
    if not concept.startswith("platform."):
        return ""
    return concept.split(".")[1].upper()


def main() -> None:
    """Resume os conceitos documentados por ocorrência contextual."""
    inventory = ROOT / "analysis/semantic/semantic_resolutions.csv"
    with inventory.open(encoding="utf-8-sig", newline="") as handle:
        counts = Counter(row["semantic_concept"] for row in csv.DictReader(handle))
    output = ROOT / "work/canonical_concepts.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["semantic_concept", "family", "description", "resolutions"])
        for name, count in sorted(counts.items()):
            description = DESCRIPTIONS.get(name, PLATFORM_DESCRIPTIONS.get(name, ""))
            writer.writerow([name, family(name), description, count])
    print(f"{len(counts)} conceitos em {output.name}")


if __name__ == "__main__":
    main()
