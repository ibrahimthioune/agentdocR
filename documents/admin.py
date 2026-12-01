"""Interface d'administration de DocAgent."""

from django.contrib import admin

from .models import ChunkDocument, Document, ResultatTraitement


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "titre",
        "statut",
        "cree_le",
        "termine_le",
    )
    list_filter = ("statut", "cree_le")
    search_fields = ("titre", "contenu_brut")
    readonly_fields = ("cree_le", "modifie_le", "termine_le", "tache_id")
    list_per_page = 50


@admin.register(ResultatTraitement)
class ResultatTraitementAdmin(admin.ModelAdmin):
    list_display = ("document", "cree_le", "modifie_le")
    search_fields = ("document__titre", "synthese", "texte_corrige")
    readonly_fields = ("cree_le", "modifie_le")


@admin.register(ChunkDocument)
class ChunkDocumentAdmin(admin.ModelAdmin):
    list_display = ("document", "index", "cree_le")
    list_filter = ("document",)
    search_fields = ("contenu",)
    exclude = ("embedding",)
