"""Icônes de l'interface : pictogrammes au trait, tous dessinés sur la même grille de 24 × 24.

Dans une page :   {{ ico('facture') }}
Le trait prend la couleur du texte qui l'entoure et suit sa taille ; aucune police ni image externe.
Pour ajouter une icône : une entrée de plus dans ICONES (formes SVG, sans remplissage).
"""
from markupsafe import Markup

_BAC = '<path d="M4.5 14.5V19a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-4.5"/>'
_CORPS_CADENAS = '<rect x="5" y="10.5" width="14" height="10" rx="2"/>'
_FEUILLE = ('<path d="M14 3H7.5A1.5 1.5 0 0 0 6 4.5v15A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V7z"/>'
            '<path d="M14 3v4h4"/>')

ICONES = {
    # ── Menu : ventes ──
    'accueil': '<path d="M3.5 10.5 12 3.5l8.5 7"/>'
               '<path d="M5.5 9.5V19a1.5 1.5 0 0 0 1.5 1.5h10a1.5 1.5 0 0 0 1.5-1.5V9.5"/>'
               '<path d="M10 20.5v-5.5h4v5.5"/>',
    'devis': _FEUILLE + '<path d="M9.5 12h5M9.5 16h3.5"/>',
    'commande': '<path d="M12 3 4 7v10l8 4 8-4V7z"/><path d="m4 7 8 4 8-4M12 11v10"/>',
    'livraison': '<path d="M5 18H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v11"/><path d="M9 18h6"/>'
                 '<path d="M13 9h4l4 4v4a1 1 0 0 1-1 1h-1"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    'facture': '<path d="M6.5 3h11v18l-2.75-2-2.75 2-2.75-2-2.75 2z"/><path d="M9.5 8h5M9.5 12h5"/>',
    'avoir': '<path d="M8.5 13.5 4 9l4.5-4.5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    'clients': '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/>'
               '<path d="M16 4.7a3.5 3.5 0 0 1 0 6.6"/><path d="M18.5 14.6a6.5 6.5 0 0 1 3 5.4"/>',
    # ── Menu : achats ──
    'commande_achat': '<path d="M9 4.5H7.5A1.5 1.5 0 0 0 6 6v13.5A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V6'
                      'a1.5 1.5 0 0 0-1.5-1.5H15"/><rect x="9" y="3" width="6" height="3.5" rx="1"/>'
                      '<path d="M9.5 11.5h5M9.5 15.5h5"/>',
    'achat': '<path d="M3 4h2.4l2.3 11h10.3l1.8-7.5H6.4"/><circle cx="9.5" cy="19" r="1.5"/>'
             '<circle cx="16.5" cy="19" r="1.5"/>',
    'avoir_achat': '<path d="M15.5 13.5 20 9l-4.5-4.5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>',
    'fournisseurs': '<path d="M3.5 20.5V11l5.5 3.5V11l5.5 3.5V4.5h5a1 1 0 0 1 1 1v15z"/>'
                    '<path d="M7.5 17.5h2M12.5 17.5h2"/>',
    # ── Menu : suivi et déclarations ──
    'echeancier': '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    'articles': '<path d="M11.5 3.5H5A1.5 1.5 0 0 0 3.5 5v6.5a1.5 1.5 0 0 0 .44 1.06l7.5 7.5a1.5 1.5 0 0 0 2.12 0'
                'l6-6a1.5 1.5 0 0 0 0-2.12l-7.5-7.5A1.5 1.5 0 0 0 11.5 3.5z"/><circle cx="8" cy="8" r="1.4"/>',
    'tva': '<path d="M18.5 5.5 5.5 18.5"/><circle cx="7.5" cy="7.5" r="2.5"/><circle cx="16.5" cy="16.5" r="2.5"/>',
    'retenues': '<circle cx="6.5" cy="7" r="2.5"/><circle cx="6.5" cy="17" r="2.5"/>'
                '<path d="M8.6 8.4 20 17.5M8.6 15.6 20 6.5"/>',
    'exports': '<path d="M12 15.5V4"/><path d="m7.5 8.5 4.5-4.5 4.5 4.5"/>' + _BAC,
    # ── Menu : administration ──
    'exercices': '<rect x="3.5" y="5" width="17" height="15.5" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    'parametres': '<path d="M4 6h7.5M16.5 6H20M4 12h2.5M11.5 12H20M4 18h9.5M18.5 18H20"/>'
                  '<circle cx="14" cy="6" r="2.2"/><circle cx="9" cy="12" r="2.2"/><circle cx="16" cy="18" r="2.2"/>',
    'utilisateurs': '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10.5" r="2"/>'
                    '<path d="M5.5 16a3.2 3.2 0 0 1 6 0"/><path d="M14.5 10h3.5M14.5 14h3.5"/>',
    'journal': '<path d="M12 3 5 5.8v5.4c0 4.4 2.9 7.9 7 9.8 4.1-1.9 7-5.4 7-9.8V5.8z"/>'
               '<path d="m9 11.8 2.2 2.2 3.9-4"/>',
    'compte': '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="10" r="2.8"/><path d="M6.6 18.3a6 6 0 0 1 10.8 0"/>',
    'deconnexion': '<path d="M10 4.5H6.5A1.5 1.5 0 0 0 5 6v12a1.5 1.5 0 0 0 1.5 1.5H10"/><path d="M10.5 12H20"/>'
                   '<path d="m16.5 8.5 3.5 3.5-3.5 3.5"/>',
    # ── Console de la plateforme ──
    'societes': '<path d="M5.5 20.5V5A1.5 1.5 0 0 1 7 3.5h10A1.5 1.5 0 0 1 18.5 5v15.5"/><path d="M3.5 20.5h17"/>'
                '<path d="M9.5 8h1M13.5 8h1M9.5 12h1M13.5 12h1"/><path d="M10.5 20.5v-4h3v4"/>',
    'cle': '<circle cx="8" cy="15.5" r="4"/><path d="M10.9 12.6 20 3.5M17 6.5l2.2 2.2M14.2 9.3l1.8 1.8"/>',
    # ── Actions ──
    'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'fermer': '<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/>',
    'valider': '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    'ok': '<circle cx="12" cy="12" r="8.5"/><path d="m8.2 12.2 2.6 2.6 5-5.2"/>',
    'modifier': '<path d="m4 20 .8-3.8L15.5 5.5a1.77 1.77 0 0 1 2.5 2.5L7.8 18.2z"/><path d="m13.5 7.5 2.5 2.5"/>',
    'supprimer': '<path d="M4.5 6.5h15"/><path d="M9.5 6.5V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2"/>'
                 '<path d="m6.5 6.5.8 12.6a1.5 1.5 0 0 0 1.5 1.4h6.4a1.5 1.5 0 0 0 1.5-1.4l.8-12.6"/>'
                 '<path d="M10 10.5v6M14 10.5v6"/>',
    'voir': '<path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12s-3.5 6.5-9.5 6.5S2.5 12 2.5 12z"/>'
            '<circle cx="12" cy="12" r="2.8"/>',
    'imprimer': '<path d="M7.5 9V4.5a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1V9"/>'
                '<path d="M7.5 17H5.5A1.5 1.5 0 0 1 4 15.5v-5A1.5 1.5 0 0 1 5.5 9h13a1.5 1.5 0 0 1 1.5 1.5v5'
                'a1.5 1.5 0 0 1-1.5 1.5h-2"/><rect x="7.5" y="13.5" width="9" height="7" rx="1"/>',
    'telecharger': '<path d="M12 4v11.5"/><path d="m7.5 11 4.5 4.5 4.5-4.5"/>' + _BAC,
    'envoyer': '<rect x="3" y="5.5" width="18" height="13" rx="2"/><path d="m4 7.5 8 6 8-6"/>',
    'cadenas': _CORPS_CADENAS + '<path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>',
    'cadenas_ouvert': _CORPS_CADENAS + '<path d="M8.5 10.5V8a3.5 3.5 0 0 1 6.7-1.4"/>',
    'pause': '<path d="M9 5.5v13M15 5.5v13"/>',
    'lecture': '<path d="M8 5v14l11-7z"/>',
    # ── Divers ──
    'document': _FEUILLE,
    'image': '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="8.5" cy="9.8" r="1.5"/>'
             '<path d="m4.5 17 4.5-4.5 3.5 3.5 2.5-2.5 4.5 4.5"/>',
    'releve': '<rect x="5" y="3.5" width="14" height="17" rx="2"/><path d="M9 3.5v17M12.5 8.5h3M12.5 12.5h3"/>',
    'alerte': '<path d="M12 4.5 3 19.5h18z"/><path d="M12 10v4.5M12 17.2v.1"/>',
    'numero': '<path d="M9.5 4 8 20M16 4l-1.5 16M4.5 9h15.5M4 15h15.5"/>',
    # ── Factures scannées ──
    'scanner': '<path d="M4 8V5.5A1.5 1.5 0 0 1 5.5 4H8M16 4h2.5A1.5 1.5 0 0 1 20 5.5V8M20 16v2.5a1.5 1.5 0 0 1-1.5 1.5H16'
               'M8 20H5.5A1.5 1.5 0 0 1 4 18.5V16"/><path d="M7.5 12h9"/>',
    'photo': '<path d="M4.5 8H7l1.5-2.5h7L17 8h2.5A1.5 1.5 0 0 1 21 9.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5v-9'
             'A1.5 1.5 0 0 1 4.5 8z"/><circle cx="12" cy="13.5" r="3.5"/>',
    'zoom_plus': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5M8 10.5h5M10.5 8v5"/>',
    'zoom_moins': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5M8 10.5h5"/>',
    'ouvrir': '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11'
              'A1.5 1.5 0 0 1 5.5 6H10"/>',
    'relire': '<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4.5v4h-4"/>',
}

_GABARIT = ('<svg class="ic{classe}" viewBox="0 0 24 24" width="1.2em" height="1.2em" fill="none" '
            'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" '
            'aria-hidden="true" focusable="false">{dessin}</svg>')


def icone(nom, classe=''):
    """Balise SVG d'une icône. Un nom inconnu ne produit rien (les tests vérifient tous les noms utilisés)."""
    dessin = ICONES.get(nom)
    if dessin is None:
        return Markup('')
    return Markup(_GABARIT.format(classe=' ' + classe if classe else '', dessin=dessin))
