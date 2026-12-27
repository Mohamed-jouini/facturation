FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 CHROMIUM_BIN=/usr/bin/chromium
WORKDIR /app

# Chromium fabrique les PDF joints aux e-mails (même rendu que l'impression à l'écran).
# Polices : Liberation pour le texte, DejaVu en secours pour un caractère inhabituel.
# Factures d'achat scannées (lecture.py) : Tesseract reconnaît les caractères d'une image ou d'une photo, en français ;
# pdftoppm (poppler-utils) change en images les pages d'un PDF sorti d'un scanner. Tout se fait sur le serveur.
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-liberation fonts-dejavu-core \
      tesseract-ocr tesseract-ocr-fra poppler-utils \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Utilisateur non-root ; /data reçoit les logos (volume)
RUN useradd --system --uid 10001 --home-dir /app facturna \
 && mkdir -p /data/logos && chown -R facturna:facturna /data

COPY --chown=facturna:facturna *.py ./
COPY --chown=facturna:facturna templates ./templates
# Logo du logiciel et icône de l'onglet
COPY --chown=facturna:facturna static ./static

# Version en service (identifiant du dernier changement), donnée par mettre-a-jour.sh ; « dev » sinon.
# Placée en dernier : changer de version ne refait ni l'installation de Chromium ni celle de Python.
ARG VERSION=dev
ENV FACTURNA_VERSION=${VERSION}

USER facturna
EXPOSE 5007
# 3 processus : un PDF ou un envoi d'e-mail en cours ne bloque pas les autres écrans
CMD ["gunicorn", "--bind", "0.0.0.0:5007", "--workers", "3", "--timeout", "120", "--access-logfile", "-", "--forwarded-allow-ips", "*", "app:app"]
