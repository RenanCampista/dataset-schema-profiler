#!/usr/bin/env python3
"""
Gera o inventário semântico inicial a partir do schema_report.json.

Saídas:
- canonical_field_inventory.csv
- inventario_semantico_46_schemas.xlsx
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}
RANK_CONFIDENCE = {3: "high", 2: "medium", 1: "low"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Gera inventário semântico inicial a partir do schema_report.json."
    )
    parser.add_argument(
        "report",
        type=Path,
        help="Caminho para o schema_report.json.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("work/inventory"),
        help="Diretório de saída (padrão: work/inventory).",
    )
    parser.add_argument(
        "--csv-only",
        action="store_true",
        help="Gera apenas o CSV, sem criar a planilha XLSX.",
    )
    return parser.parse_args()


def platforms_for_schema(schema: dict[str, Any]) -> list[str]:
    """Infere plataformas a partir dos caminhos das fontes."""
    return sorted(
        {source.split("/", 1)[0].upper() for source in schema.get("sources", []) if "/" in source}
    )


def classify_field(field: str) -> tuple[str, str, str, str, str]:
    """
    Retorna:
        semantic_group_candidate
        semantic_concept_candidate
        candidate_label
        confidence
        classification_rationale

    Importante:
    esta é uma sugestão heurística baseada em nomes de campos.
    Campos ambíguos devem ser revisados com amostras reais.
    """
    f = field.lower()

    # ------------------------------------------------------------------
    # Atributos derivados / processamento
    # ------------------------------------------------------------------
    if f in {
        "sentimento",
        "tom_discursivo",
        "crítica",
        "critica",
        "engagement_fb",
        "engagement_score_view",
        "overperforming_score",
    }:
        return (
            "analysis",
            "analysis.derived_annotation",
            "atributo analítico/derivado",
            "high",
            "nome indica processamento ou análise prévia",
        )

    if f in {"error", "error_code", "warning", "warning_code"}:
        return (
            "ingestion",
            "ingestion.status",
            "erro/aviso de processamento",
            "high",
            "campo explícito de erro ou aviso",
        )

    if any(
        token in f
        for token in (
            "sponsor",
            "sponsored",
            "partnership",
            "branded_content",
            "paid_partnership",
            "adurl",
        )
    ):
        return (
            "commercial",
            "commercial.sponsorship",
            "patrocínio/parceria comercial",
            "high",
            "campo relacionado a publicidade ou patrocínio",
        )

    # ------------------------------------------------------------------
    # Relações: quote / repost / reply / forward / mention
    # ------------------------------------------------------------------
    if f.startswith("quoted_") or "quote" in f:
        if "user_id" in f:
            code, label = (
                "relation.quote.author_id",
                "identificador do autor citado",
            )
        elif "user" in f:
            code, label = (
                "relation.quote.author",
                "autor da publicação citada",
            )
        elif "text" in f:
            code, label = (
                "relation.quote.text",
                "texto da publicação citada",
            )
        elif any(token in f for token in ("created", "date", "time")):
            code, label = (
                "relation.quote.timestamp",
                "data/hora da publicação citada",
            )
        elif f.endswith("_id") or f == "quoted_id":
            code, label = (
                "relation.quote.target_id",
                "identificador da publicação citada",
            )
        else:
            code, label = (
                "relation.quote.other",
                "metadado da publicação citada",
            )

        confidence = "medium" if code == "relation.quote.other" else "high"
        return ("relation", code, label, confidence, "campo quoted/quote")

    if f.startswith("rt_") or "retweet" in f or f == "is_retweet":
        if "user_id" in f:
            code, label = (
                "relation.repost.author_id",
                "identificador do autor republicado",
            )
        elif "user" in f:
            code, label = (
                "relation.repost.author",
                "autor da publicação republicada",
            )
        elif "text" in f:
            code, label = (
                "relation.repost.text",
                "texto da publicação republicada",
            )
        elif any(token in f for token in ("created", "date", "time")):
            code, label = (
                "relation.repost.timestamp",
                "data/hora da publicação republicada",
            )
        elif f.endswith("_id") or f == "rt_id":
            code, label = (
                "relation.repost.target_id",
                "identificador da publicação republicada",
            )
        elif "count" in f:
            return (
                "engagement",
                "engagement.reposts",
                "quantidade de republicações",
                "high",
                "rt/retweet + count",
            )
        else:
            code, label = (
                "relation.repost.other",
                "metadado de republicação",
            )

        confidence = "medium" if code == "relation.repost.other" else "high"
        return ("relation", code, label, confidence, "campo rt/retweet")

    if f in {"fwd_from_chat_id", "fwd_from_user_id"}:
        return (
            "relation",
            "relation.forward.origin_id",
            "identificador da origem do encaminhamento",
            "high",
            "campo fwd_from_*",
        )

    if f in {
        "reply_to",
        "reply_to_id",
        "reply_id",
        "parentcommentid",
        "shared_post_id",
    } or f.startswith("reply_to_"):
        if "user_id" in f:
            return (
                "relation",
                "relation.reply.author_id",
                "identificador do autor relacionado à resposta",
                "high",
                "reply + user_id",
            )
        if "user" in f:
            return (
                "relation",
                "relation.reply.author",
                "autor relacionado à resposta",
                "medium",
                "reply + user",
            )
        return (
            "relation",
            "relation.reply.target_id",
            "identificador do conteúdo respondido/relacionado",
            "high",
            "campo explícito de reply/parent/shared",
        )

    if f == "reply_user":
        return (
            "relation",
            "relation.reply.author",
            "autor relacionado à resposta",
            "medium",
            "campo reply_user",
        )

    if f in {"reply", "replies", "replies_number"}:
        return (
            "engagement",
            "engagement.replies",
            "respostas ou quantidade de respostas",
            "medium",
            "nome indica replies; requer inspeção do tipo de valor",
        )

    if any(token in f for token in ("mentions_user", "tagged_users", "video_mention_list")):
        code = "relation.mention.author_id" if f.endswith("_id") else "relation.mention.author"
        return (
            "relation",
            code,
            "usuários mencionados/marcados",
            "high",
            "campo de menção ou marcação",
        )

    if f in {"to_user_id", "via_bot_id"}:
        return (
            "relation",
            "relation.actor_reference",
            "referência a outro ator/bot",
            "medium",
            "campo relacional de usuário ou bot",
        )

    if f == "sourceshortcode":
        return (
            "relation",
            "relation.source_content_id",
            "identificador do conteúdo de origem",
            "medium",
            "source + shortcode",
        )

    # ------------------------------------------------------------------
    # Mídia
    # ------------------------------------------------------------------
    if f in {"alt_text", "accessibilitycaption", "image_text"}:
        return (
            "media",
            "media.alt_text",
            "texto alternativo/associado à mídia",
            "high",
            "campo de acessibilidade ou imagem",
        )

    if "thumbnail" in f:
        return (
            "media",
            "media.thumbnail",
            "miniatura da mídia",
            "high",
            "campo thumbnail",
        )

    if f == "mime_type":
        return (
            "media",
            "media.mime_type",
            "tipo MIME da mídia",
            "high",
            "campo MIME type",
        )

    if any(token in f for token in ("audio", "music")):
        if "url" in f:
            return (
                "media",
                "media.audio_url",
                "URL de áudio/música",
                "high",
                "audio/music + url",
            )
        if f.endswith("_id"):
            return (
                "media",
                "media.audio_id",
                "identificador de áudio/música",
                "high",
                "audio/music + id",
            )
        return (
            "media",
            "media.audio",
            "metadado de áudio/música",
            "medium",
            "campo relacionado a áudio ou música",
        )

    if "video" in f:
        if any(token in f for token in ("duration", "length")):
            return (
                "media",
                "media.duration",
                "duração da mídia/vídeo",
                "high",
                "video + duration/length",
            )
        if "url" in f or "link" in f:
            return (
                "media",
                "media.video_url",
                "URL do vídeo",
                "high",
                "video + url/link",
            )
        if f.endswith("id") or f.endswith("_id"):
            return (
                "media",
                "media.video_id",
                "identificador do vídeo",
                "high",
                "video + id",
            )
        if "view" in f or "play" in f:
            return (
                "engagement",
                "engagement.views",
                "visualizações/reproduções",
                "high",
                "video + view/play",
            )
        if "title" in f:
            return (
                "content",
                "content.title",
                "título do vídeo/conteúdo",
                "high",
                "video + title",
            )
        if "description" in f:
            return (
                "content",
                "content.description",
                "descrição do vídeo/conteúdo",
                "high",
                "video + description",
            )
        return (
            "media",
            "media.video_metadata",
            "metadado específico de vídeo",
            "medium",
            "campo relacionado a vídeo",
        )

    if f in {
        "media",
        "media_url",
        "media_link",
        "media_expanded_url",
        "mcl_url",
        "attachments",
        "multimedia",
    } or f.startswith("media_"):
        if "duration" in f:
            return (
                "media",
                "media.duration",
                "duração da mídia",
                "high",
                "media + duration",
            )
        if "type" in f:
            return (
                "media",
                "media.type",
                "tipo de mídia",
                "high",
                "media + type",
            )
        if "title" in f:
            return (
                "media",
                "media.title",
                "título da mídia",
                "high",
                "media + title",
            )
        if "description" in f:
            return (
                "media",
                "media.description",
                "descrição da mídia",
                "high",
                "media + description",
            )
        if "url" in f or "link" in f:
            return (
                "media",
                "media.url",
                "URL da mídia",
                "high",
                "media + url/link",
            )
        return (
            "media",
            "media.attachment",
            "mídia/anexo associado",
            "medium",
            "campo genérico de mídia/anexo",
        )

    if f.startswith("dimensions.") or f == "dimension":
        return (
            "media",
            "media.dimensions",
            "dimensões da mídia",
            "high",
            "campo de dimensões",
        )

    if f == "duration":
        return (
            "media",
            "media.duration",
            "duração da mídia",
            "medium",
            "campo genérico duration",
        )

    if any(
        token in f
        for token in (
            "display_url",
            "displayurl",
            "full_picture",
            "picture",
            "photo",
            "photos",
            "images",
        )
    ):
        return (
            "media",
            "media.image",
            "imagem/foto associada ao conteúdo",
            "medium",
            "campo relacionado a imagem ou foto",
        )

    # ------------------------------------------------------------------
    # Geografia
    # ------------------------------------------------------------------
    if f in {
        "latitude",
        "longitude",
        "geo_latitude",
        "geo_longitude",
        "geo_coordinates_0",
        "geo_coordinates_1",
        "bounding_box",
    } or f.startswith("geo_"):
        return (
            "geo",
            "geo.coordinates",
            "coordenadas geográficas",
            "high",
            "campo explícito de geolocalização",
        )

    if f in {
        "location",
        "locationname",
        "location_details",
        "place",
        "country",
        "country_code",
        "region_code",
    }:
        return (
            "geo",
            "geo.place",
            "localização/lugar associado ao conteúdo",
            "medium",
            "campo de localização geográfica",
        )

    # ------------------------------------------------------------------
    # Canal / página / grupo
    # ------------------------------------------------------------------
    if f.startswith("channel") or f in {
        "group_name",
        "facebook_page",
        "page_name",
        "page_category",
        "page_description",
        "page_admin_top_country",
        "page_created",
        "nomepage",
        "surface.id",
        "surface.name",
        "surface.type",
        "surface.username",
    }:
        if "subscriber" in f:
            return (
                "container",
                "container.audience_count",
                "número de inscritos/seguidores do canal",
                "high",
                "channel + subscribers",
            )
        if f.endswith("id") or f.endswith(".id"):
            return (
                "container",
                "container.id",
                "identificador de canal/página/grupo",
                "high",
                "container + id",
            )
        if "description" in f:
            return (
                "container",
                "container.description",
                "descrição de canal/página/grupo",
                "high",
                "container + description",
            )
        if "created" in f:
            return (
                "container",
                "container.created_at",
                "data de criação de canal/página/grupo",
                "high",
                "container + created",
            )
        if "category" in f:
            return (
                "container",
                "container.category",
                "categoria do canal/página/grupo",
                "high",
                "container + category",
            )
        if "country" in f:
            return (
                "container",
                "container.country",
                "país associado ao canal/página/grupo",
                "high",
                "container + country",
            )
        if "title" in f or "name" in f or f.endswith(".username") or f == "nomepage":
            return (
                "container",
                "container.name",
                "nome/título de canal/página/grupo",
                "medium",
                "container + name/title",
            )
        return (
            "container",
            "container.metadata",
            "metadado de canal/página/grupo",
            "medium",
            "campo relacionado a container social",
        )

    # ------------------------------------------------------------------
    # Autor / perfil
    # ------------------------------------------------------------------
    author_like = (
        f.startswith("author_")
        or f.startswith("user_")
        or f.startswith("profile")
        or f
        in {
            "username",
            "nickname",
            "owner",
            "owner.id",
            "post_owner.id",
            "post_owner.name",
            "post_owner.username",
            "post_owner.type",
            "from.name",
            "from_user",
            "from_user_id",
            "from_id",
            "comment_user",
            "comment_user_url",
            "post_user",
            "name_click_to_view_profile",
            "is_verified",
            "followers",
            "followerscount",
            "followers_at_posting",
            "posts_count",
        }
    )

    if author_like:
        if any(token in f for token in ("followers", "follower_count", "followerscount")):
            return (
                "author",
                "author.followers_count",
                "quantidade de seguidores do autor/conta",
                "medium",
                "campo de followers associado a conta/autor",
            )
        if any(token in f for token in ("following", "friends")):
            return (
                "author",
                "author.following_count",
                "quantidade de perfis seguidos/amigos",
                "high",
                "author/user + following/friends",
            )
        if any(
            token in f
            for token in (
                "statuses",
                "tweets",
                "video_count",
                "digg_count",
                "heart_count",
                "favorites",
                "favorited",
                "listed",
                "posts_count",
            )
        ):
            return (
                "author",
                "author.activity_metric",
                "métrica de atividade do autor",
                "medium",
                "author/user + métrica de atividade",
            )
        if "verified" in f:
            return (
                "author",
                "author.verified",
                "status de verificação do autor",
                "high",
                "author/user + verified",
            )
        if any(token in f for token in ("protected", "private")):
            return (
                "author",
                "author.privacy",
                "status de privacidade do autor",
                "high",
                "author/user + protected/private",
            )
        if "created" in f:
            return (
                "author",
                "author.created_at",
                "data de criação da conta",
                "high",
                "author/user + created",
            )
        if "description" in f or "bio" in f:
            return (
                "author",
                "author.description",
                "biografia/descrição do autor",
                "high",
                "author/user + description/bio",
            )
        if "lang" in f:
            return (
                "author",
                "author.language",
                "idioma do autor/perfil",
                "high",
                "author/user + lang",
            )
        if "time_zone" in f:
            return (
                "author",
                "author.timezone",
                "fuso horário do autor",
                "high",
                "author/user + timezone",
            )
        if "url" in f:
            return (
                "author",
                "author.url",
                "URL do autor/perfil",
                "high",
                "author/user + url",
            )
        if "image" in f:
            return (
                "author",
                "author.profile_image",
                "imagem de perfil do autor",
                "high",
                "author/user + image",
            )
        if "location" in f:
            return (
                "author",
                "author.location",
                "localização declarada do autor",
                "high",
                "author/user + location",
            )
        if f.endswith("_id") or f in {
            "profile_id",
            "profileid",
            "owner.id",
            "post_owner.id",
            "from_id",
            "from_user_id",
        }:
            return (
                "author",
                "author.external_id",
                "identificador externo do autor",
                "high",
                "author/user/profile + id",
            )
        if any(
            token in f
            for token in (
                "username",
                "user_name",
                "full_name",
                "name",
                "nickname",
                "owner",
                "from_user",
            )
        ):
            return (
                "author",
                "author.name",
                "nome/username do autor",
                "medium",
                "author/user + name/username",
            )
        return (
            "author",
            "author.metadata",
            "metadado do autor",
            "medium",
            "campo associado ao autor/perfil",
        )

    # ------------------------------------------------------------------
    # Identificadores / temporal / conteúdo
    # ------------------------------------------------------------------
    if f in {
        "id",
        "post_id",
        "postid",
        "idpost",
        "content_id",
        "facebook_id",
        "pk",
        "unique_id",
        "shortcode",
        "comment_id",
        "commentid",
    }:
        if "comment" in f:
            return (
                "comment",
                "comment.external_id",
                "identificador externo do comentário",
                "high",
                "comment + id",
            )
        return (
            "content",
            "content.external_id",
            "identificador externo do conteúdo",
            "medium" if f == "id" else "high",
            "campo de ID do conteúdo",
        )

    if f in {
        "post_created",
        "post_created_date",
        "post_created_time",
        "post_published",
        "post_published_sql",
        "post_published_unix",
        "date_posted",
        "date_created",
        "created",
        "created_at",
        "createdtime",
        "createdtime_utc",
        "creation_time",
        "create_time",
        "taken_at_timestamp",
        "timestamp",
        "date",
        "time",
        "publishedat",
        "original_date",
    }:
        confidence = "medium" if f in {"date", "time", "created", "created_at"} else "high"
        return (
            "content",
            "content.published_at",
            "data/hora de publicação/criação do conteúdo",
            confidence,
            "campo temporal de conteúdo",
        )

    if f == "comment_date":
        return (
            "comment",
            "comment.published_at",
            "data/hora do comentário",
            "high",
            "comment + date",
        )

    if f in {"modified_time", "edit_date"}:
        return (
            "content",
            "content.modified_at",
            "data/hora de edição/modificação",
            "high",
            "campo edit/modified",
        )

    if f in {
        "text",
        "tweet_text",
        "message",
        "post_message",
        "post_content",
        "caption",
        "voice_to_text",
        "edge_media_to_caption.edges",
    }:
        return (
            "content",
            "content.text",
            "conteúdo textual da publicação",
            "high",
            "campo textual principal",
        )

    if f == "comment":
        return (
            "comment",
            "comment.text",
            "texto do comentário",
            "high",
            "campo comment",
        )

    if f == "title":
        return (
            "content",
            "content.title",
            "título do conteúdo",
            "medium",
            "campo title genérico",
        )

    if f == "description":
        return (
            "content",
            "content.description_or_actor",
            "descrição; requer contexto para desambiguar",
            "low",
            "campo description genérico",
        )

    if f in {"lang", "iso_language_code"}:
        return (
            "content",
            "content.language",
            "idioma do conteúdo",
            "high",
            "campo de idioma",
        )

    if f in {"hashtags", "hashtag_names", "hashtag_comment"}:
        return (
            "content",
            "content.hashtags",
            "hashtags associadas ao conteúdo",
            "high",
            "campo hashtag",
        )

    if f in {"tags", "terms"}:
        return (
            "content",
            "content.tags_or_collection_terms",
            "tags/termos; requer contexto",
            "low",
            "campo genérico de tags/termos",
        )

    # ------------------------------------------------------------------
    # URLs
    # ------------------------------------------------------------------
    if f == "comment_url":
        return (
            "comment",
            "comment.url",
            "URL do comentário",
            "high",
            "comment + url",
        )

    if f in {
        "url",
        "post_url",
        "posturl",
        "post_link",
        "status_url",
        "sourcelink",
        "final_link",
        "link_real",
        "tweet_id_click_to_view_url",
    }:
        return (
            "content",
            "content.url",
            "URL/permalink do conteúdo",
            "medium",
            "campo URL/link de conteúdo",
        )

    if f in {
        "link",
        "link_text",
        "link_domain",
        "link_attachment.link",
        "link_attachment.name",
        "link_attachment.caption",
        "link_attachment.description",
    }:
        return (
            "content",
            "content.link_attachment",
            "link/anexo de link associado ao conteúdo",
            "high",
            "campo de link attachment",
        )

    if f == "urls":
        return (
            "content",
            "content.urls",
            "URLs extraídas do conteúdo",
            "high",
            "campo plural urls",
        )

    # ------------------------------------------------------------------
    # Engajamento
    # ------------------------------------------------------------------
    if f in {
        "like_count",
        "likecount",
        "likes",
        "likes_number",
        "likes_count_fb",
        "countlike",
        "edge_liked_by.count",
        "edge_media_preview_like.count",
        "statistics.like_count",
        "digg_count",
    }:
        return (
            "engagement",
            "engagement.likes",
            "quantidade de curtidas",
            "high",
            "campo explícito de curtidas",
        )

    if f == "likes_at_posting":
        return (
            "author",
            "author.audience_metric_at_posting",
            "métrica da conta no momento da publicação",
            "medium",
            "likes at posting refere-se ao estado da conta/fonte",
        )

    if f in {
        "comment_count",
        "commentcount",
        "comments",
        "comments_count_fb",
        "num_comments",
        "countcomment",
        "edge_media_to_comment.count",
        "statistics.comment_count",
    }:
        return (
            "engagement",
            "engagement.comments",
            "quantidade de comentários",
            "high",
            "campo explícito de comentários",
        )

    if f in {
        "share_count",
        "shares",
        "shares_count_fb",
        "countshare",
        "forwards",
        "statistics.share_count",
    }:
        return (
            "engagement",
            "engagement.shares",
            "quantidade de compartilhamentos/encaminhamentos",
            "high",
            "campo share/forward",
        )

    if f in {
        "view_count",
        "viewcount",
        "views",
        "post_views",
        "total_views",
        "videoviewcount",
        "countseen",
        "play_count",
        "statistics.views",
        "total_views_for_all_crossposts",
    }:
        return (
            "engagement",
            "engagement.views",
            "quantidade de visualizações/reproduções",
            "high",
            "campo view/play",
        )

    if f == "statistics.views_date_last_refreshed":
        return (
            "engagement",
            "engagement.metrics_refreshed_at",
            "data de atualização das métricas de visualização",
            "high",
            "statistics.views + refresh date",
        )

    if f in {"favorite_count", "favoritecount", "favorites"}:
        return (
            "engagement",
            "engagement.favorites",
            "quantidade de favoritos",
            "high",
            "campo favorite",
        )

    if f == "retweets":
        return (
            "engagement",
            "engagement.reposts",
            "quantidade de republicações",
            "high",
            "campo retweets",
        )

    if any(
        token in f for token in ("reaction", "angry", "care", "haha", "love", "sad", "wow", "stars")
    ):
        return (
            "engagement",
            "engagement.reactions",
            "reações ao conteúdo",
            "high",
            "campo de reação",
        )

    if "total_interactions" in f:
        return (
            "engagement",
            "engagement.total",
            "métrica agregada de engajamento",
            "medium",
            "campo de interações agregadas",
        )

    # ------------------------------------------------------------------
    # Tipo / fonte / proveniência / flags
    # ------------------------------------------------------------------
    if f in {"type", "content_type", "product_type"}:
        return (
            "content",
            "content.type",
            "tipo do conteúdo",
            "medium",
            "campo type genérico",
        )

    if f in {"source", "tweet_source", "view_source"}:
        return (
            "content",
            "content.source_client",
            "origem/cliente/coletor do conteúdo",
            "medium",
            "campo source",
        )

    if f in {
        "input",
        "input_url",
        "discovery_input",
        "match_term",
        "matchterm",
        "match_type",
    }:
        return (
            "provenance",
            "provenance.collection_query",
            "termo/entrada usado na coleta",
            "high",
            "campo de input/match da coleta",
        )

    if f in {
        "comments_disabled",
        "commentsdisabled",
        "like_and_view_counts_disabled",
        "licensedcontent",
        "livebroadcastcontent",
        "is_stem_verified",
        "has_handshake",
    }:
        return (
            "platform_specific",
            "platform_specific.flag",
            "flag/status específico da plataforma",
            "medium",
            "campo booleano/status específico",
        )

    if f in {"account", "by", "name"}:
        return (
            "ambiguous",
            "ambiguous.identity",
            "identidade/nome; requer contexto",
            "low",
            "campo genérico",
        )

    if f == "isprivateuser":
        return (
            "author",
            "author.privacy",
            "status de privacidade do autor/conta",
            "high",
            "campo indica se a conta/usuário é privada",
        )

    if f == "isverifieduser":
        return (
            "author",
            "author.verified",
            "status de verificação do autor",
            "high",
            "campo indica se a conta/usuário é verificada",
        )

    if f == "latest_comments":
        return (
            "comment",
            "comment.embedded_preview",
            "lista embutida de comentários recentes da publicação",
            "high",
            "amostra contém comentários recentes com usuário, texto e métricas",
        )

    if f == "mediacount":
        return (
            "media",
            "media.count",
            "quantidade de mídias associadas ao conteúdo",
            "medium",
            "nome do campo indica contagem de mídia; dataset observado não possui valores",
        )

    if f == "effect_info_list":
        return (
            "media",
            "media.effects",
            "efeitos aplicados à mídia/vídeo",
            "high",
            "estrutura contém effect_id, effect_name e effect_photo_url",
        )

    if f == "definition":
        return (
            "media",
            "media.video_definition",
            "definição/qualidade do vídeo",
            "high",
            "valores observados como 'hd'",
        )

    if f == "coauthor_producers":
        return (
            "relation",
            "relation.coauthor",
            "coautores/produtores associados ao conteúdo",
            "high",
            "amostras observadas contêm usernames de contas associadas "
            "como coautores/produtores da publicação",
        )

    return (
        "unclassified",
        "unclassified",
        "conceito ainda não classificado",
        "low",
        "nenhuma regra semântica aplicada",
    )


def build_inventory(report: dict[str, Any]) -> dict[str, list[list[Any]]]:
    schema_field_rows: list[list[Any]] = []

    aggregated: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "platforms": set(),
            "schemas": set(),
            "sources": 0,
            "logical_datasets": 0,
            "raw_variants": set(),
            "example_sources": [],
            "groups": set(),
            "concept_codes": set(),
            "concept_labels": set(),
            "confidences": [],
            "rationales": set(),
        }
    )

    for schema in report.get("schemas", []):
        schema_id = schema["schema_id"]
        platforms = platforms_for_schema(schema)
        platform_text = ", ".join(platforms)
        source_examples = schema.get("sources", [])[:3]

        for field in schema.get("headers", []):
            group, concept_code, concept_label, confidence, rationale = classify_field(field)

            raw_variants = sorted(schema.get("raw_header_variants", {}).get(field, []))

            generic_ambiguous = field in {
                "id",
                "name",
                "description",
                "type",
                "source",
                "url",
                "date",
                "time",
                "created",
                "created_at",
                "tags",
                "terms",
                "account",
                "by",
            }

            if confidence == "low" or generic_ambiguous or concept_code == "unclassified":
                review_priority = "high"
            elif confidence == "medium":
                review_priority = "medium"
            else:
                review_priority = "low"

            schema_field_rows.append(
                [
                    schema_id,
                    platform_text,
                    field,
                    " | ".join(raw_variants),
                    group,
                    concept_code,
                    concept_label,
                    confidence,
                    review_priority,
                    schema.get("count_sources", 0),
                    schema.get("count_logical_datasets", 0),
                    schema.get("content_kind", ""),
                    " | ".join(source_examples),
                    rationale,
                    "needs_review",
                ]
            )

            acc = aggregated[field]
            acc["platforms"].update(platforms)
            acc["schemas"].add(schema_id)
            acc["sources"] += schema.get("count_sources", 0)
            acc["logical_datasets"] += schema.get("count_logical_datasets", 0)
            acc["raw_variants"].update(raw_variants)

            for source in source_examples:
                if source not in acc["example_sources"] and len(acc["example_sources"]) < 3:
                    acc["example_sources"].append(source)

            acc["groups"].add(group)
            acc["concept_codes"].add(concept_code)
            acc["concept_labels"].add(concept_label)
            acc["confidences"].append(confidence)
            acc["rationales"].add(rationale)

    inventory_rows: list[list[Any]] = []

    for field, acc in aggregated.items():
        group = next(iter(acc["groups"])) if len(acc["groups"]) == 1 else "MULTIPLE"
        concept_code = (
            next(iter(acc["concept_codes"])) if len(acc["concept_codes"]) == 1 else "MULTIPLE"
        )
        concept_label = (
            next(iter(acc["concept_labels"]))
            if len(acc["concept_labels"]) == 1
            else "múltiplas interpretações candidatas"
        )

        min_confidence = RANK_CONFIDENCE[
            min(CONFIDENCE_RANK[value] for value in acc["confidences"])
        ]

        if concept_code == "MULTIPLE" or min_confidence == "low":
            review_priority = "high"
        elif min_confidence == "medium":
            review_priority = "medium"
        else:
            review_priority = "low"

        inventory_rows.append(
            [
                field,
                group,
                concept_code,
                concept_label,
                min_confidence,
                review_priority,
                ", ".join(sorted(acc["platforms"])),
                len(acc["schemas"]),
                acc["sources"],
                acc["logical_datasets"],
                " | ".join(sorted(acc["raw_variants"])),
                " | ".join(sorted(acc["schemas"])),
                " | ".join(acc["example_sources"]),
                " | ".join(sorted(acc["rationales"])),
                "needs_review",
            ]
        )

    priority_order = {"high": 0, "medium": 1, "low": 2}
    inventory_rows.sort(
        key=lambda row: (
            priority_order.get(row[5], 3),
            row[1],
            row[2],
            row[0],
        )
    )

    concept_acc: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "fields": set(),
            "schemas": set(),
            "platforms": set(),
            "sources": 0,
            "confidences": [],
        }
    )

    for row in schema_field_rows:
        key = (row[4], row[5], row[6])
        acc = concept_acc[key]
        acc["fields"].add(row[2])
        acc["schemas"].add(row[0])
        acc["platforms"].update(
            platform.strip() for platform in row[1].split(",") if platform.strip()
        )
        acc["sources"] += row[9]
        acc["confidences"].append(row[7])

    concept_rows: list[list[Any]] = []

    for (group, code, label), acc in concept_acc.items():
        min_confidence = RANK_CONFIDENCE[
            min(CONFIDENCE_RANK[value] for value in acc["confidences"])
        ]

        concept_rows.append(
            [
                group,
                code,
                label,
                min_confidence,
                len(acc["fields"]),
                len(acc["schemas"]),
                acc["sources"],
                ", ".join(sorted(acc["platforms"])),
                " | ".join(sorted(acc["fields"])),
                "needs_review",
            ]
        )

    concept_rows.sort(key=lambda row: (row[0], row[1]))

    platform_schema_ids: dict[str, set[str]] = defaultdict(set)
    platform_fields: dict[str, set[str]] = defaultdict(set)
    platform_sources: Counter[str] = Counter()
    platform_logical_datasets: dict[str, set[str]] = defaultdict(set)

    for schema in report.get("schemas", []):
        for platform in platforms_for_schema(schema):
            platform_schema_ids[platform].add(schema["schema_id"])
            platform_fields[platform].update(schema.get("headers", []))
            platform_sources[platform] += schema.get("count_sources", 0)
            platform_logical_datasets[platform].update(schema.get("logical_datasets", []))

    platform_rows = [
        [
            platform,
            len(platform_schema_ids[platform]),
            len(platform_fields[platform]),
            platform_sources[platform],
            len(platform_logical_datasets[platform]),
        ]
        for platform in sorted(platform_schema_ids)
    ]

    schema_rows = [
        [
            schema["schema_id"],
            ", ".join(platforms_for_schema(schema)),
            schema.get("num_columns", len(schema.get("headers", []))),
            schema.get("count_sources", 0),
            schema.get("count_logical_datasets", 0),
            schema.get("content_kind", ""),
            ", ".join(schema.get("content_kinds", [])),
            " | ".join(schema.get("headers", [])),
            " | ".join(schema.get("sources", [])[:3]),
        ]
        for schema in sorted(
            report.get("schemas", []),
            key=lambda item: item["schema_id"],
        )
    ]

    return {
        "inventory": inventory_rows,
        "schema_fields": schema_field_rows,
        "concepts": concept_rows,
        "platforms": platform_rows,
        "schemas": schema_rows,
    }


CSV_HEADERS = [
    "normalized_field",
    "semantic_group_candidate",
    "semantic_concept_candidate",
    "candidate_label",
    "confidence",
    "review_priority",
    "platforms",
    "num_schemas",
    "num_sources",
    "num_logical_datasets",
    "raw_variants",
    "schema_ids",
    "example_sources",
    "classification_rationale",
    "status",
]

SCHEMA_FIELD_HEADERS = [
    "schema_id",
    "platform",
    "source_field",
    "raw_variants",
    "semantic_group_candidate",
    "semantic_concept_candidate",
    "candidate_label",
    "confidence",
    "review_priority",
    "schema_source_count",
    "schema_logical_dataset_count",
    "content_kind",
    "example_sources",
    "classification_rationale",
    "status",
]

CONCEPT_HEADERS = [
    "semantic_group",
    "semantic_concept_candidate",
    "candidate_label",
    "confidence_floor",
    "unique_fields",
    "schemas",
    "source_occurrences",
    "platforms",
    "source_fields",
    "status",
]

PLATFORM_HEADERS = [
    "platform",
    "exact_schemas",
    "unique_fields",
    "source_occurrences",
    "logical_datasets",
]

SCHEMA_HEADERS = [
    "schema_id",
    "platforms",
    "num_columns",
    "count_sources",
    "count_logical_datasets",
    "content_kind",
    "content_kinds",
    "fields",
    "example_sources",
]


def write_csv(path: Path, rows: list[list[Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(CSV_HEADERS)
        writer.writerows(rows)


def write_xlsx(
    path: Path,
    report: dict[str, Any],
    data: dict[str, list[list[Any]]],
) -> None:
    try:
        import xlsxwriter  # type: ignore
    except ImportError as exc:
        raise SystemExit(
            "Para gerar o XLSX, instale a dependência:\n"
            "    poetry add xlsxwriter\n"
            "Ou execute com --csv-only."
        ) from exc

    workbook = xlsxwriter.Workbook(path)

    title_fmt = workbook.add_format(
        {
            "bold": True,
            "font_color": "white",
            "bg_color": "#1F4E78",
            "font_size": 16,
            "align": "center",
            "valign": "vcenter",
        }
    )
    header_fmt = workbook.add_format(
        {
            "bold": True,
            "font_color": "white",
            "bg_color": "#1F4E78",
            "text_wrap": True,
            "valign": "top",
        }
    )
    _note_fmt = workbook.add_format(
        {
            "bg_color": "#FFF2CC",
            "text_wrap": True,
            "valign": "top",
        }
    )
    wrap_fmt = workbook.add_format({"text_wrap": True, "valign": "top"})

    # --------------------------------------------------------------
    # Resumo
    # --------------------------------------------------------------
    worksheet = workbook.add_worksheet("Resumo")
    worksheet.merge_range("A1:F1", "Inventário semântico inicial", title_fmt)

    high = sum(row[5] == "high" for row in data["inventory"])
    medium = sum(row[5] == "medium" for row in data["inventory"])
    low = sum(row[5] == "low" for row in data["inventory"])
    unclassified = sum(row[2] == "unclassified" for row in data["inventory"])

    summary_rows = [
        ("Versão do profiler", report.get("metadata", {}).get("profiler_version")),
        ("Schemas exatos", report.get("summary", {}).get("num_exact_schemas")),
        ("Plataformas", len(data["platforms"])),
        ("Ocorrências schema × campo", len(data["schema_fields"])),
        ("Campos normalizados distintos", len(data["inventory"])),
        ("Revisão alta", high),
        ("Revisão média", medium),
        ("Revisão baixa", low),
        ("Sem classificação automática", unclassified),
    ]

    worksheet.write_row(2, 0, ["Indicador", "Valor"], header_fmt)

    for row_index, row in enumerate(summary_rows, start=3):
        worksheet.write_row(row_index, 0, row)

    worksheet.set_column("A:A", 32)
    worksheet.set_column("B:B", 18)
    worksheet.set_column("C:F", 18)

    # --------------------------------------------------------------
    # Função auxiliar de escrita
    # --------------------------------------------------------------
    def add_table_sheet(
        name: str,
        headers: list[str],
        rows: list[list[Any]],
        widths: dict[int, int] | None = None,
        priority_col: int | None = None,
        status_col: int | None = None,
    ) -> None:
        ws = workbook.add_worksheet(name)
        ws.freeze_panes(1, 0)
        ws.write_row(0, 0, headers, header_fmt)

        for row_index, row in enumerate(rows, start=1):
            for column_index, value in enumerate(row):
                ws.write(row_index, column_index, value, wrap_fmt)

        if rows:
            ws.add_table(
                0,
                0,
                len(rows),
                len(headers) - 1,
                {
                    "columns": [{"header": header} for header in headers],
                    "style": "Table Style Medium 2",
                },
            )
        else:
            ws.autofilter(0, 0, 1, len(headers) - 1)

        for column_index in range(len(headers)):
            width = 20
            if widths and column_index in widths:
                width = widths[column_index]
            ws.set_column(column_index, column_index, width)

        if priority_col is not None and rows:
            first_row = 1
            last_row = len(rows)

            ws.conditional_format(
                first_row,
                priority_col,
                last_row,
                priority_col,
                {
                    "type": "text",
                    "criteria": "containing",
                    "value": "high",
                    "format": workbook.add_format({"bg_color": "#F4CCCC"}),
                },
            )
            ws.conditional_format(
                first_row,
                priority_col,
                last_row,
                priority_col,
                {
                    "type": "text",
                    "criteria": "containing",
                    "value": "medium",
                    "format": workbook.add_format({"bg_color": "#FFF2CC"}),
                },
            )
            ws.conditional_format(
                first_row,
                priority_col,
                last_row,
                priority_col,
                {
                    "type": "text",
                    "criteria": "containing",
                    "value": "low",
                    "format": workbook.add_format({"bg_color": "#D9EAD3"}),
                },
            )

        if status_col is not None and rows:
            ws.data_validation(
                1,
                status_col,
                len(rows),
                status_col,
                {
                    "validate": "list",
                    "source": ["needs_review", "reviewed", "approved"],
                },
            )

    add_table_sheet(
        "Inventario_semantico",
        CSV_HEADERS,
        data["inventory"],
        widths={
            0: 24,
            1: 22,
            2: 30,
            3: 36,
            4: 12,
            5: 15,
            6: 25,
            10: 40,
            11: 45,
            12: 45,
            13: 36,
            14: 15,
        },
        priority_col=5,
        status_col=14,
    )

    add_table_sheet(
        "Schema_campos",
        SCHEMA_FIELD_HEADERS,
        data["schema_fields"],
        widths={
            0: 20,
            1: 18,
            2: 24,
            3: 32,
            4: 22,
            5: 30,
            6: 36,
            7: 12,
            8: 15,
            12: 45,
            13: 36,
            14: 15,
        },
        priority_col=8,
        status_col=14,
    )

    add_table_sheet(
        "Conceitos_candidatos",
        CONCEPT_HEADERS,
        data["concepts"],
        widths={
            0: 22,
            1: 30,
            2: 36,
            3: 14,
            7: 24,
            8: 50,
            9: 15,
        },
        status_col=9,
    )

    add_table_sheet(
        "Plataformas",
        PLATFORM_HEADERS,
        data["platforms"],
        widths={0: 20, 1: 16, 2: 16, 3: 20, 4: 18},
    )

    add_table_sheet(
        "Schemas",
        SCHEMA_HEADERS,
        data["schemas"],
        widths={
            0: 20,
            1: 20,
            2: 14,
            3: 16,
            4: 22,
            5: 16,
            6: 24,
            7: 60,
            8: 60,
        },
    )

    workbook.close()


def main() -> None:
    args = parse_args()

    if not args.report.exists():
        raise SystemExit(f"Relatório não encontrado: {args.report}")

    with args.report.open(encoding="utf-8") as file:
        report = json.load(file)

    expected_schemas = report.get("summary", {}).get("num_exact_schemas")
    schemas = report.get("schemas", [])

    if not schemas:
        raise SystemExit("O relatório não possui a seção 'schemas' necessária para o inventário.")

    if expected_schemas is not None and len(schemas) != expected_schemas:
        print(
            "Aviso: summary.num_exact_schemas difere da quantidade "
            f"de objetos em schemas ({expected_schemas} != {len(schemas)})."
        )

    args.output_dir.mkdir(parents=True, exist_ok=True)

    data = build_inventory(report)

    csv_path = args.output_dir / "canonical_field_inventory.csv"
    xlsx_path = args.output_dir / "inventario_semantico_46_schemas.xlsx"

    write_csv(csv_path, data["inventory"])

    if not args.csv_only:
        write_xlsx(xlsx_path, report, data)

    high = sum(row[5] == "high" for row in data["inventory"])
    medium = sum(row[5] == "medium" for row in data["inventory"])
    low = sum(row[5] == "low" for row in data["inventory"])
    unclassified = sum(row[2] == "unclassified" for row in data["inventory"])

    print("Inventário semântico gerado.")
    print(f"Schemas: {len(schemas)}")
    print(f"Ocorrências schema campo: {len(data['schema_fields'])}")
    print(f"Campos normalizados distintos: {len(data['inventory'])}")
    print(f"Revisão alta: {high}")
    print(f"Revisão média: {medium}")
    print(f"Revisão baixa: {low}")
    print(f"Sem classificação automática: {unclassified}")
    print(f"CSV: {csv_path}")

    if not args.csv_only:
        print(f"XLSX: {xlsx_path}")


if __name__ == "__main__":
    main()
