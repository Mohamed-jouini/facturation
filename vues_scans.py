"""Factures d'achat scannées : du fichier reçu à la facture enregistrée.

« Scanner une facture » (liste des factures d'achat) envoie un PDF, une image ou une photo prise au téléphone.
Le fichier est gardé dans la table scans, puis lu (lecture.py). Le formulaire d'achat s'ouvre alors rempli de ce que
la lecture a trouvé (facture_lue.py), le scan affiché à côté : l'utilisateur vérifie, corrige, enregistre — la
facture est créée et le scan devient sa pièce jointe. Rien n'entre dans les achats sans cette vérification ; un scan
laissé de côté reste dans la liste « à vérifier » jusqu'à ce qu'on l'enregistre ou qu'on le supprime.

La page de saisie est /scans/<n>/new : une page de saisie comme les autres (elle finit par /new), que la flèche
« Précédent » du navigateur saute une fois la facture enregistrée (voir le script en tête de templates/base.html).
"""
import io
import re
import threading
import time

from flask import abort, flash, g, request, send_file

import facture_lue
import fichiers
import lecture
import pdf
from app import (CSP, PUBLIC_ENDPOINTS, app, db, exercice_courant, get_societe, get_tva_options, go, noter_suppression,
                 one, q, refus_saisie, rows, saisie_gardee)
from vues_documents import MAX_PIECE, SaisieRefusee, creer_document, form_lignes, formulaire_document, liste_tiers

MAX_SCANS = 40                              # scans en attente de vérification, au plus, par société
LISTE = '/documents?type=achat'             # la liste où l'on scanne et où attendent les scans à vérifier
TYPE = 'achat'
PUBLIC_ENDPOINTS.add('healthz_lecture')


# ─── CE QUE LA LECTURE PROPOSE ────────────────────────────────────────────────
def proposition(scan, fournisseurs=None):
    """Ce que le texte du scan permet de proposer (voir facture_lue.analyser), avec les fournisseurs d'aujourd'hui :
    un fournisseur créé entre-temps est donc reconnu à la prochaine ouverture."""
    soc = get_societe()
    return facture_lue.analyser(scan['texte'], liste_tiers(TYPE) if fournisseurs is None else fournisseurs,
                                soc['matricule_fiscal'], soc['raison_sociale'], get_tva_options(), soc['timbre'])


def lire_scan(sid):
    """Lit (ou relit) le fichier d'un scan et note ce qui en sort. Renvoie le scan à jour."""
    scan = one("SELECT id, nom, mime, contenu FROM scans WHERE id=%s AND document_id IS NULL", (sid,))
    if not scan:
        return None
    r = lecture.lire(bytes(scan['contenu']), scan['mime'])
    return one("""UPDATE scans SET etat=%s, moyen=%s, texte=%s, remarque=%s, pages=%s WHERE id=%s
                  RETURNING id, nom, mime, taille, pages, etat, moyen, texte, remarque, ajoute_par, created_at""",
               ('lu' if r['texte'] else 'illisible', r['moyen'], r['texte'], r['erreur'][:300], r['pages'], sid))


def _annoncer(scan):
    """Message affiché après la lecture d'un scan : ce qui a été trouvé, ou pourquoi il faudra saisir à la main."""
    nom = scan['nom'][:80]
    if scan['etat'] != 'lu':
        flash(f"« {nom} » est joint, mais la lecture automatique n'a pas abouti ({scan['remarque'] or 'rien de lisible'}). "
              "Saisissez la facture à la main, le scan sous les yeux.", 'warning')
        return
    p = proposition(scan)
    if p['trouves']:
        flash(f"« {nom} » lu : {', '.join(p['trouves'])}"
              + (f" ; à saisir : {', '.join(p['manques'])}" if p['manques'] else '')
              + ". Vérifiez chaque champ avant d'enregistrer.", 'success')
    else:
        flash(f"« {nom} » est joint, mais le logiciel n'y a rien reconnu d'utile. "
              "Saisissez la facture à la main, le scan sous les yeux.", 'warning')


def scans_en_attente():
    """Scans reçus et pas encore enregistrés en facture, le plus récent d'abord, chacun avec ce que la lecture y a
    trouvé ('lu' : la proposition, ou None s'il n'a pas été lu)."""
    attente = rows("""SELECT id, nom, mime, taille, pages, etat, moyen, texte, remarque, ajoute_par, created_at
                      FROM scans WHERE document_id IS NULL ORDER BY id DESC""")
    fournisseurs = liste_tiers(TYPE) if attente else []
    noms = {t['id']: t['raison_sociale'] for t in fournisseurs}
    for s in attente:
        s['lu'] = proposition(s, fournisseurs) if s['etat'] == 'lu' else None
        s['fournisseur'] = noms.get(s['lu']['tiers_id']) if s['lu'] else None
    return attente


app.add_template_global(scans_en_attente, 'scans_en_attente')
app.add_template_global(lecture.resume_etat, 'lecture_manque')


# ─── ENVOI, LECTURE, SUPPRESSION ──────────────────────────────────────────────
@app.route('/scans', methods=['POST'])
def scan_envoyer():
    """Reçoit un ou plusieurs fichiers. Un seul : il est lu tout de suite et son formulaire s'ouvre. Plusieurs :
    ils attendent dans la liste, chacun lu à son ouverture."""
    recus = [fs for fs in request.files.getlist('scans') if fs and fs.filename]
    if not recus:
        flash('Aucun fichier choisi.', 'error')
        return go(LISTE)
    en_attente = one("SELECT COUNT(*) AS n FROM scans WHERE document_id IS NULL")['n']
    gardes = []
    for fs in recus:
        if en_attente + len(gardes) >= MAX_SCANS:
            flash(f"{MAX_SCANS} factures scannées attendent déjà d'être vérifiées : enregistrez-les ou supprimez-les "
                  "avant d'en ajouter.", 'error')
            break
        data = fs.stream.read(MAX_PIECE + 1)
        if len(data) > MAX_PIECE:
            flash(f'« {fs.filename[:80]} » dépasse 10 Mo.', 'error')
            continue
        genre = fichiers.type_fichier(data[:16])
        if not genre:
            flash(f'« {fs.filename[:80]} » refusé : seuls les PDF et les images (JPG, PNG, WEBP, GIF) sont acceptés.', 'error')
            continue
        ext, mime = genre
        gardes.append(one("""INSERT INTO scans (nom, mime, taille, contenu, ajoute_par) VALUES (%s,%s,%s,%s,%s)
                             RETURNING id""", (fichiers.nom_propre(fs.filename, ext), mime, len(data), data,
                                               g.user['username']))['id'])
    if not gardes:
        return go(LISTE)
    if len(gardes) > 1:
        flash(f"{len(gardes)} factures scannées reçues : ouvrez-les une par une pour les vérifier et les enregistrer.", 'success')
        return go(LISTE)
    db().commit()                   # le fichier est à l'abri avant la lecture, qui peut durer
    lu = lire_scan(gardes[0])
    if not lu:                      # supprimé pendant sa lecture, depuis un autre poste
        return go(LISTE)
    _annoncer(lu)
    return go(f'/scans/{gardes[0]}/new')


def _scan_en_attente(sid, verrou=False):
    """Le scan, s'il attend encore. Déjà enregistré : renvoi vers sa facture. Inconnu ou supprimé : page introuvable
    (app.introuvable ramène alors à la liste si l'on vient de le supprimer)."""
    scan = one("""SELECT id, nom, mime, taille, pages, etat, moyen, texte, remarque, document_id, ajoute_par, created_at
                  FROM scans WHERE id=%s""" + (" FOR UPDATE" if verrou else ''), (sid,))
    if not scan:
        abort(404)
    if scan['document_id']:
        flash(f"Cette facture scannée (« {scan['nom'][:80]} ») est déjà enregistrée : la voici.", 'warning')
        return None, go(f"/documents/{scan['document_id']}")
    return scan, None


@app.route('/scans/<int:sid>/lire', methods=['POST'])
def scan_lire(sid):
    scan, renvoi = _scan_en_attente(sid)
    if renvoi:
        return renvoi
    relu = lire_scan(sid)
    if not relu:                    # supprimé entre-temps, depuis un autre onglet
        abort(404)
    _annoncer(relu)
    return go(f'/scans/{sid}/new')


@app.route('/scans/<int:sid>/delete', methods=['POST'])
def scan_supprimer(sid):
    scan, renvoi = _scan_en_attente(sid)
    if renvoi:
        return renvoi
    q("DELETE FROM scans WHERE id=%s", (sid,))
    flash(f"Facture scannée « {scan['nom'][:80]} » supprimée (elle n'était pas enregistrée dans les achats).", 'warning')
    noter_suppression(f'/scans/{sid}', LISTE, f"Facture scannée « {scan['nom'][:50]} »")
    return go(LISTE)


# ─── LE FICHIER, MONTRÉ À CÔTÉ DU FORMULAIRE ──────────────────────────────────
@app.route('/scans/<int:sid>/fichier')
def scan_fichier(sid):
    s = one("SELECT nom, mime, contenu FROM scans WHERE id=%s AND document_id IS NULL", (sid,))
    if not s:
        abort(404)
    r = send_file(io.BytesIO(bytes(s['contenu'])), mimetype=s['mime'], download_name=s['nom'],
                  as_attachment=request.args.get('dl') == '1')
    if s['mime'] == 'application/pdf':
        # Un PDF est montré dans un cadre de la page de saisie quand le serveur ne sait pas en faire des images :
        # cette réponse, et elle seule, accepte d'être encadrée — par le logiciel lui-même, jamais par un autre site
        r.headers['X-Frame-Options'] = 'SAMEORIGIN'
        r.headers['Content-Security-Policy'] = CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return r


@app.route('/scans/<int:sid>/page/<int:numero>')
def scan_page(sid, numero):
    """Image d'une page d'un scan en PDF, pour l'afficher à côté du formulaire (ordinateur et téléphone)."""
    s = one("SELECT mime, contenu, pages FROM scans WHERE id=%s AND document_id IS NULL", (sid,))
    if not s or s['mime'] != 'application/pdf' or not 1 <= numero <= max(s['pages'], 1):
        abort(404)
    try:
        image = lecture.image_de_page(bytes(s['contenu']), numero)
    except lecture.LectureImpossible:
        abort(404)
    return send_file(io.BytesIO(image), mimetype='image/jpeg')


# ─── SAISIE : le formulaire d'achat, rempli par la lecture ────────────────────
def _fournisseur_nouveau(f):
    """Fournisseur saisi dans le formulaire (« Nouveau fournisseur ») : (son identifiant, son nom s'il vient d'être
    créé). S'il existe déjà — même matricule fiscal ou même nom — c'est lui qui est repris, sans doublon."""
    nom, matricule = f.get('nouveau_nom', '').strip()[:200], f.get('nouveau_mf', '').strip()[:60]
    if not nom:
        raise SaisieRefusee('Le nom du nouveau fournisseur est obligatoire (ou choisissez un fournisseur de la liste).')
    cle = facture_lue.cle_matricule(matricule)
    for t in liste_tiers(TYPE):
        if (cle is not None and facture_lue.cle_matricule(t['matricule_fiscal']) == cle) \
                or t['raison_sociale'].strip().lower() == nom.lower():
            return t['id'], None
    return one("INSERT INTO tiers (type, raison_sociale, matricule_fiscal) VALUES ('fournisseur', %s, %s) RETURNING id",
               (nom, matricule))['id'], nom


def _valeurs_proposees(p, saisie):
    """Valeurs montrées dans le formulaire : celles d'une saisie refusée juste avant, telles qu'elles ont été tapées ;
    sinon celles que la lecture propose."""
    if saisie:
        lignes = [{'description': d, 'quantite': qte, 'prix_unitaire': pu, 'tva': tva, 'remise': remise}
                  for d, qte, pu, tva, remise in form_lignes(saisie)]
        tiers = saisie.get('client_id', '')
        return {'du_scan': False, 'numero': saisie.get('numero', ''), 'date_doc': saisie.get('date_doc', ''),
                'date_echeance': saisie.get('date_echeance', ''), 'exercice': saisie.get('exercice', ''),
                'tiers': 'nouveau' if tiers == 'nouveau' else (int(tiers) if tiers.isdigit() else None),
                'nouveau_nom': saisie.get('nouveau_nom', ''), 'nouveau_mf': saisie.get('nouveau_mf', ''),
                'timbre': bool(saisie.get('avec_timbre')), 'notes': saisie.get('notes', ''), 'lignes': lignes}
    nouveau = p['nouveau'] or {}
    return {'du_scan': True, 'numero': p['numero'], 'date_doc': p['date'].isoformat() if p['date'] else '',
            'date_echeance': p['echeance'].isoformat() if p['echeance'] else '', 'exercice': '',
            # Fournisseur à créer proposé d'office seulement si la facture porte un matricule fiscal inconnu : sinon
            # c'est sans doute un fournisseur de la liste que la lecture n'a pas reconnu, et l'utilisateur le choisit
            'tiers': p['tiers_id'] or ('nouveau' if nouveau.get('matricule') else None),
            'nouveau_nom': nouveau.get('nom', ''), 'nouveau_mf': nouveau.get('matricule', ''),
            'timbre': p['timbre'], 'notes': '', 'lignes': p['lignes']}


@app.route('/scans/<int:sid>/new', methods=['GET', 'POST'])
def scan_new(sid):
    scan, renvoi = _scan_en_attente(sid, verrou=request.method == 'POST')
    if renvoi:
        return renvoi
    if request.method == 'POST':
        f = request.form
        try:
            tiers_id, cree = _fournisseur_nouveau(f) if f.get('client_id') == 'nouveau' else (None, None)
            doc_id, message = creer_document(f, TYPE, request.files.getlist('pieces'), tiers_id=tiers_id)
        except SaisieRefusee as e:
            db().rollback()                 # rien n'est gardé d'une saisie refusée (ni le fournisseur ajouté au passage)
            return refus_saisie(str(e))
        if cree:
            flash(f'Fournisseur « {cree} » ajouté.', 'success')
        # Le scan devient la pièce jointe de la facture ; il ne pourra plus en créer une autre
        q("""INSERT INTO pieces (document_id, nom, mime, taille, contenu, ajoute_par)
             SELECT %s, nom, mime, taille, contenu, ajoute_par FROM scans WHERE id=%s""", (doc_id, sid))
        q("UPDATE scans SET document_id=%s, contenu=''::bytea, texte='' WHERE id=%s", (doc_id, sid))
        flash(message + ' Le scan y est joint.', 'success')
        return go(f'/documents/{doc_id}')
    p = proposition(scan) if scan['etat'] == 'lu' else None
    v = _valeurs_proposees(p or facture_lue.analyser(''), saisie_gardee())
    v['du_scan'] = v['du_scan'] and p is not None        # rien n'est dit « lu sur le scan » si le scan n'a pas été lu
    # Le texte lu, tel qu'on peut le consulter sous l'image : une image difficile en a plusieurs lectures
    scan['texte_montre'] = scan['texte'].replace(facture_lue.SEPARATEUR, '\n\n───── autre lecture de la même image ─────\n\n')
    return formulaire_document(TYPE, v['exercice'] or exercice_courant(), scan=scan, lu=p, pre=v,
                               images_pdf=bool(lecture.etat()['pdftoppm']))


# ─── ÉTAT DE LA LECTURE, SANS CONNEXION ───────────────────────────────────────
ESSAI_HTML = ('<!doctype html><html lang="fr"><meta charset="utf-8"><body style="font:22pt Arial,sans-serif;margin:30mm">'
              '<p>Facture N° ESSAI-2026-0042</p><p>Total TTC &nbsp; 1 488,500</p></body></html>')
_ESSAI = {}
_VERROU_ESSAI = threading.Lock()


def essai_lecture():
    """Essai complet de la chaîne des scans : une page d'essai est fabriquée en PDF, changée en image, lue par Tesseract,
    et l'on y cherche ce qui y est écrit. Renvoie '' si tout va bien, sinon ce qui manque.

    Un essai réussi vaut pour toute la vie du processus ; un essai manqué est refait au plus toutes les cinq minutes
    (une panne passagère au démarrage ne reste pas affichée, et l'adresse, publique, ne coûte presque rien au serveur)."""
    with _VERROU_ESSAI:
        if 'bilan' not in _ESSAI or (_ESSAI['bilan'] and time.time() - _ESSAI['heure'] > 300):
            manque = lecture.resume_etat()
            if not manque:
                try:
                    # Comparaison sans les espaces, en majuscules, O et zéro confondus : seule compte la chaîne des outils
                    lu = re.sub(r'\s+', '', lecture.lire_scanne(pdf.html_vers_pdf(ESSAI_HTML))).upper().replace('O', '0')
                    if 'ESSAI-2026-0042' not in lu or '1488,500' not in lu:
                        manque = "la page d'essai a été mal lue"
                except (lecture.LectureImpossible, pdf.PdfIndisponible) as e:
                    manque = f"essai impossible ({e})"
                except Exception as e:          # ne doit jamais donner une page d'erreur
                    manque = f"essai impossible ({e.__class__.__name__})"
            _ESSAI.update(bilan=manque, heure=time.time())
            print(f"[facturna] Lecture des factures scannées : {manque or 'essai réussi'}", flush=True)
        return _ESSAI['bilan']


@app.route('/healthz/lecture')
def healthz_lecture():
    """« lecture ok », ou ce qui manque sur ce serveur pour lire les factures scannées. Lisible sans connexion, comme
    /healthz : sert à vérifier une mise à jour. Ne dit aucun numéro de version."""
    manque = essai_lecture()
    return ('lecture ok' if not manque else f'lecture incomplète : {manque}'), 200, {'Content-Type': 'text/plain; charset=utf-8'}
