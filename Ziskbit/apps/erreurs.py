# -*- coding: utf-8 -*-
"""Messages d'erreur clairs pour Ziskbit.

Au lieu d'afficher « [WinError 67] ... » ou une trace brute, chaque
interface traduit l'exception en français : ce qui s'est passé, la cause
probable et quoi faire. Deux usages :

- ``erreurs.court(exc)``  : une ligne, pour un label de statut ;
- ``erreurs.afficher(...)`` : fenêtre structurée avec le détail technique.
"""

import json
import socket
import urllib.error

_CODES = {
    67: "Appareil ou dossier réseau introuvable — vérifie qu'il est allumé, sur le même réseau, et le chemin exact (ex : \\\\SERVEUR\\p).",
    53: "Chemin réseau introuvable — appareil éteint, hors ligne, ou nom mal orthographié.",
    5: "Accès refusé — il faut des droits supplémentaires, ou l'appareil refuse l'accès invité.",
    1219: "Le PC a déjà une connexion ouverte vers cet appareil avec d'autres identifiants — déconnecte d'abord le lecteur concerné.",
    1326: "Identifiants refusés — vérifie l'utilisateur et le mot de passe.",
    2: "Fichier ou dossier introuvable.",
    13: "Accès refusé — le fichier est protégé ou utilisé par un autre programme.",
    10060: "Délai dépassé — l'appareil ne répond pas (éteint, hors ligne, ou pare-feu).",
    10061: "Connexion refusée — le service ne tourne pas sur cet appareil ou ce port.",
    10065: "Appareil injoignable — hors ligne, ou pare-feu qui bloque.",
    10048: "Le port de recherche Tuya est déjà utilisé. Ferme les autres volets Éclairage ou le programme qui utilise ce port, puis réessaie.",
}

_HTTP = {
    401: "Accès refusé par le service (identifiant ou jeton manquant).",
    403: "Accès interdit par le service.",
    404: "Ressource introuvable — le service qui tourne est peut-être une ancienne version.",
    429: "Trop de requêtes — réessaie dans un instant.",
}


def http(code):
    if code in _HTTP:
        return _HTTP[code]
    if code >= 500:
        return f"Le service a eu une panne interne (HTTP {code})."
    if code >= 400:
        return f"Le service a refusé la demande (HTTP {code})."
    return f"Le service a répondu un code inhabituel (HTTP {code})."


def court(exc):
    """Une ligne claire et actionnable, pour un label de statut."""
    numero = getattr(exc, "errno", None)
    if numero in _CODES:
        return _CODES[numero]
    if isinstance(exc, urllib.error.HTTPError):
        return http(exc.code)
    if isinstance(exc, urllib.error.URLError):
        raison = getattr(exc, "reason", exc)
        return f"Service ou serveur injoignable ({court(raison)})."
    if isinstance(exc, (ConnectionRefusedError,)):
        return _CODES[10061]
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return _CODES[10060]
    if isinstance(exc, json.JSONDecodeError):
        return "Fichier de configuration illisible (contenu invalide) — corrige-le ou supprime-le pour repartir de zéro."
    if isinstance(exc, ModuleNotFoundError):
        return f"Bibliothèque Python manquante ({exc.name}) — installe-la avec pip, ou relance l'installation de Ziskbit."
    if isinstance(exc, PermissionError):
        return _CODES[5]
    if isinstance(exc, FileNotFoundError):
        return _CODES[2]
    texte = str(exc).strip()
    return texte or exc.__class__.__name__


def complet(exc, contexte=""):
    """Message structuré (constat, cause, détail) pour une fenêtre."""
    entete = f"{contexte} a échoué." if contexte else "L'opération a échoué."
    return (
        f"{entete}\n\n"
        f"Ce qui se passe : {court(exc)}\n\n"
        f"Détail technique : {exc.__class__.__name__}: {exc}"
    )


def afficher(parent, titre, exc, contexte=""):
    """Fenêtre d'erreur structurée ; parent = fenêtre tkinter (optionnel)."""
    try:
        from tkinter import messagebox
        if parent is not None:
            messagebox.showerror(titre, complet(exc, contexte), parent=parent)
        else:
            messagebox.showerror(titre, complet(exc, contexte))
    except Exception:
        pass
