# -*- coding: utf-8 -*-
"""Gestionnaire des tâches des processus Ziskbit du client.

Le détecteur est partagé avec ``ram_globale`` : aucune commande n'est exécutée
sur un processus qui n'est plus identifié avec la même ligne de commande.
Les services supervisés sont pilotés par l'API locale du superviseur, jamais
par ``taskkill``.
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

DOSSIER = Path(__file__).resolve().parent
if str(DOSSIER) not in sys.path:
    sys.path.insert(0, str(DOSSIER))

import erreurs
import geometrie_volets
import ram_globale
from ui_commun import _iconer


API_SUPERVISEUR = "http://127.0.0.1:8420"
SERVICES_SUPERVISES = {
    "stockage": "stockage-service.py",
    "nfc": "nfc-serveur.py",
    "midi": "midi-nexus.py",
    "camera": "camera-surveillance.py",
    "telephone": "telephone-surveillance.py",
    "temperature": "evenements_systeme.py",
    "monitoring_lcd": "monitoring-lcd-service.py",
}
FICHIER_JOURNAL = Path(
    os.environ.get("TEMP") or os.environ.get("TMP") or str(Path.home())
) / "ziskbit-gestionnaire-taches.log"
CREATE_NO_WINDOW = 0x08000000
DETACHE = 0x00000008

BG = "#171b29"
CARTE = "#232a3d"
TEXT = "#eef0fa"
MUTED = "#a8b0c7"
ACCENT = "#5868f5"
DANGER = "#eb5757"
LINE = "#353d55"


def journaliser(action, detail=""):
    """Journalise une action sans recopier la ligne de commande sensible."""
    try:
        ligne = "%s  %s%s\n" % (
            time.strftime("%d/%m/%Y %H:%M:%S"), action,
            (" — " + str(detail)) if detail else "")
        with FICHIER_JOURNAL.open("a", encoding="utf-8", errors="replace") as flux:
            flux.write(ligne)
    except OSError:
        pass


def _nom_script(processus):
    return str(processus.get("script") or "").replace("/", "\\").rsplit("\\", 1)[-1].lower()


COLONNES_TRI = {"nom": "Nom", "type": "Type", "pid": "PID",
                "ram": "RAM", "cpu": "CPU"}


def _nombre_tri(valeur, type_nombre):
    try:
        return type_nombre(valeur or 0)
    except (TypeError, ValueError):
        return 0


def _cle_tri(processus, colonne):
    if colonne in ("pid", "ram"):
        return _nombre_tri(processus.get(colonne if colonne == "pid" else "rss"), int)
    if colonne == "cpu":
        return _nombre_tri(processus.get("cpu"), float)
    return str(processus.get(colonne) or "").casefold()


def trier_lignes(lignes, colonne="ram", sens="desc"):
    """Tri stable : primaire numérique/texte, puis PID et nom pour les égalités."""
    if colonne not in COLONNES_TRI:
        colonne = "ram"
    sens = "asc" if sens == "asc" else "desc"
    lignes.sort(key=lambda p: (_nombre_tri(p.get("pid"), int),
                               str(p.get("nom") or "").casefold()))
    lignes.sort(key=lambda p: _cle_tri(p, colonne), reverse=(sens == "desc"))
    return lignes


def construire_lignes(processus, colonne="ram", sens="desc"):
    """Construit les lignes triées et le total sans double compte des PID.

    Les services sont des threads du processus ``ziskbit-services.py``.  On
    ajoute donc une ligne logique par service, marquées ``partage=True`` ;
    leur RAM n'est pas additionnée une seconde fois au total.
    """
    if processus is None:
        return [], None
    lignes = []
    total_octets = 0
    pids_vus = set()
    for original in processus:
        try:
            pid = int(original["pid"])
        except (KeyError, TypeError, ValueError):
            continue
        if pid in pids_vus:
            continue
        pids_vus.add(pid)
        p = dict(original)
        p["rss"] = int(p.get("rss") or 0)
        total_octets += p["rss"]
        p["cmdline_reelle"] = str(p.get("cmdline") or "")
        p["cle"] = ("pid", pid)
        p["partage"] = False
        p["service"] = None
        if _nom_script(p) == "ziskbit-services.py":
            p["type"] = "Superviseur"
            lignes.append(p)
            for service in SERVICES_SUPERVISES:
                logique = dict(p)
                logique.update({
                    "cle": ("service", pid, service),
                    "nom": service,
                    "type": "Service supervisé",
                    "service": service,
                    "partage": True,
                    "cmdline": p["cmdline_reelle"] + "  [service : %s]" % service,
                })
                lignes.append(logique)
        else:
            lignes.append(p)
    return trier_lignes(lignes, colonne, sens), int(round(total_octets / 1048576))


def processus_identifie(processus):
    """Retrouve le PID seulement si sa cmdline correspond exactement."""
    courant = ram_globale.processus_ziskbit()
    if courant is None:
        return None
    pid = processus.get("pid")
    cmdline = processus.get("cmdline_reelle") or processus.get("cmdline") or ""
    for candidat in courant:
        if (candidat.get("pid") == pid
                and (candidat.get("cmdline") or "") == cmdline):
            return candidat
    return None


def api_service(nom, action):
    """Appelle une action de service sur le superviseur local."""
    if nom not in SERVICES_SUPERVISES or action not in ("arreter", "demarrer"):
        raise ValueError("Service ou action inconnu.")
    url = "%s/%s/%s" % (API_SUPERVISEUR, action, nom)
    try:
        with urllib.request.urlopen(url, timeout=4) as reponse:
            donnees = json.loads(reponse.read().decode("utf-8"))
        resultat = donnees.get("resultat")
        if resultat == "impossible":
            return False, "Le superviseur ne peut pas appliquer cette action."
        return True, str(resultat or "OK")
    except Exception as exc:
        return False, erreurs.court(exc)


def _taskkill(pid, arborescence=True):
    """Tue uniquement un PID déjà revalidé comme processus Ziskbit."""
    commande = ["taskkill", "/F"]
    if arborescence:
        commande.append("/T")
    commande.extend(["/PID", str(int(pid))])
    try:
        resultat = subprocess.run(
            commande, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=10,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except Exception as exc:
        raise RuntimeError(erreurs.court(exc))
    if resultat.returncode != 0:
        raise RuntimeError("taskkill a échoué (code %d)." % resultat.returncode)


def _pythonw():
    candidat = Path(sys.executable).with_name("pythonw.exe")
    if candidat.is_file():
        return str(candidat)
    return shutil.which("pythonw.exe") or sys.executable


def commande_redemarrage(processus):
    """Reconstruit une commande sûre à partir d'un processus revalidé."""
    arguments = list(processus.get("arguments") or [])
    script = processus.get("script")
    if script:
        index = next((i for i, argument in enumerate(arguments)
                      if argument == script), None)
        if index is None:
            nom = ram_globale._nom_fichier(script)
            index = next((i for i, argument in enumerate(arguments)
                          if ram_globale._nom_fichier(argument) == nom), None)
        if index is None:
            raise ValueError("Script de relance introuvable.")
        cwd = processus.get("cwd") or str(Path(script).parent)
        return [_pythonw(), script] + arguments[index + 1:], cwd
    if arguments:
        executable = arguments[0]
        nom = ram_globale._nom_fichier(executable)
        if "ziskbit" in nom and nom.endswith(".exe"):
            return [executable] + arguments[1:], processus.get("cwd") or None
    raise ValueError("Commande de relance indisponible pour ce processus.")


def _lancer(commande, cwd):
    try:
        subprocess.Popen(
            commande, cwd=cwd or None, close_fds=True,
            creationflags=DETACHE if os.name == "nt" else 0)
    except Exception as exc:
        raise RuntimeError(erreurs.court(exc))


def _redemarrer_processus(processus):
    commande, cwd = commande_redemarrage(processus)
    pid = int(processus["pid"])
    nom = processus.get("nom") or str(pid)
    journaliser("Redémarrage demandé", "%s (PID %s)" % (nom, pid))
    try:
        if pid == os.getpid():
            # Ne pas tue /T le nouvel enfant du gestionnaire lui-même.
            _lancer(commande, cwd)
            _taskkill(pid, arborescence=False)
        else:
            # Tray et panneau ont un mutex : arrêter l'ancien avant de lancer.
            _taskkill(pid, arborescence=True)
            _lancer(commande, cwd)
    except Exception as exc:
        raise RuntimeError("Redémarrage impossible : %s" % erreurs.court(exc))
    journaliser("Redémarrage effectué", "%s (PID %s)" % (nom, pid))
    return "Redémarrage de %s demandé." % nom


def realiser_action(processus, action):
    """Exécute une action après une nouvelle identification du processus."""
    service = processus.get("service")
    courant = processus_identifie(processus)
    if courant is None:
        raise PermissionError(
            "Processus non identifié ou ligne de commande modifiée : action refusée.")

    if service in SERVICES_SUPERVISES:
        if _nom_script(courant) != "ziskbit-services.py":
            raise PermissionError("Le processus superviseur a changé : action refusée.")
        nom = courant.get("nom") or service
        if action == "arreter":
            ok, detail = api_service(service, "arreter")
            if not ok:
                raise RuntimeError("Arrêt de %s impossible : %s" % (service, detail))
            journaliser("Arrêt de service", "%s — %s" % (service, detail))
            return "Arrêt du service %s demandé." % service
        if action == "redemarrer":
            ok, detail = api_service(service, "arreter")
            if not ok:
                raise RuntimeError("Arrêt de %s impossible : %s" % (service, detail))
            ok, detail = api_service(service, "demarrer")
            if not ok:
                raise RuntimeError("Redémarrage de %s impossible : %s" % (service, detail))
            journaliser("Redémarrage de service", "%s — %s" % (service, detail))
            return "Service %s redémarré." % service
        raise ValueError("Action de service inconnue.")

    if action == "tuer":
        pid = int(courant["pid"])
        nom = courant.get("nom") or str(pid)
        _taskkill(pid, arborescence=True)
        journaliser("Tuer effectué", "%s (PID %s)" % (nom, pid))
        return "Processus %s arrêté." % nom
    if action == "redemarrer":
        return _redemarrer_processus(courant)
    raise ValueError("Action inconnue.")


class GestionnaireTaches(tk.Tk):
    """Fenêtre responsive de supervision et d'actions sur les processus."""

    def __init__(self):
        super().__init__()
        self.title("Ziskbit · Gestionnaire des tâches")
        self.configure(bg=BG)
        self.geometry("1100x650")
        self.minsize(560, 360)
        _iconer(self, "ziskbit-config.ico", "Ziskbit.GestionnaireTaches")
        if not geometrie_volets.restaurer(self, "gestionnaire_taches"):
            self.geometry("1100x650")
        self.protocol("WM_DELETE_WINDOW", self.fermer)

        self._lignes = {}
        self._ordre = []
        self._file_ui = queue.Queue()
        self._action_en_cours = False
        self._ferme = False
        self._largeur_courante = None
        self.tri_colonne = "ram"
        self.tri_sens = "desc"
        self.total_var = tk.StringVar(value="RAM totale : …")
        self.statut_var = tk.StringVar(value="Actualisation…")
        self._construire()
        self.actualiser()
        self.after(100, self._poll_ui)
        self.after(1500, self._tick)

    def _construire(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        entete = tk.Frame(self, bg=BG)
        entete.grid(row=0, column=0, sticky="we", padx=12, pady=(12, 4))
        entete.columnconfigure(0, weight=1)
        tk.Label(entete, text="PROCESSUS ZISKBIT", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 15)).grid(row=0, column=0, sticky="w")
        tk.Label(entete, textvariable=self.total_var, bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 11)).grid(row=1, column=0, sticky="w", pady=(4, 0))
        tk.Button(entete, text="Actualiser", command=self.actualiser,
                  bg=CARTE, fg=TEXT, activebackground=LINE, activeforeground=TEXT,
                  relief="flat", padx=10, pady=4, cursor="hand2").grid(
                      row=0, column=1, rowspan=2, sticky="e")

        note_cadre = tk.Frame(self, bg=BG)
        note_cadre.grid(row=1, column=0, sticky="we", padx=12, pady=(0, 8))
        self.note = tk.Label(
            note_cadre, bg=BG, fg=MUTED, justify="left", anchor="w",
            text=("Les services supervisés partagent le PID du superviseur ; "
                  "leur RAM n'est pas comptée plusieurs fois. Les actions de service "
                  "passent par l'API locale, jamais par taskkill."),
            font=("Segoe UI", 9))
        self.note.pack(fill="x")
        self.note_cadre = note_cadre
        self.rowconfigure(1, weight=0)
        self.rowconfigure(2, weight=1)

        cadre = tk.Frame(self, bg=BG)
        cadre.grid(row=2, column=0, sticky="nsew", padx=12)
        cadre.columnconfigure(0, weight=1)
        cadre.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(cadre, bg=BG, highlightthickness=0,
                                xscrollcommand=None)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scroll = tk.Scrollbar(cadre, orient="vertical", command=self.canvas.yview)
        self.scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.lignes = tk.Frame(self.canvas, bg=BG)
        self.canvas_window = self.canvas.create_window((0, 0), window=self.lignes, anchor="nw")
        self.entete_colonnes = tk.Frame(
            self.lignes, bg=CARTE, highlightthickness=1,
            highlightbackground=LINE, padx=8, pady=4)
        self.entetes = {}
        for colonne, texte in COLONNES_TRI.items():
            label = tk.Label(
                self.entete_colonnes, text=texte, bg=CARTE, fg=MUTED,
                anchor="e" if colonne in ("pid", "ram", "cpu") else "w",
                font=("Segoe UI Semibold", 9), cursor="hand2")
            label.bind("<Button-1>", lambda _e, c=colonne: self.changer_tri(c))
            self.entetes[colonne] = label
        self.entete_colonnes.pack(fill="x", expand=True, pady=(0, 6))
        self._positionner_entete(False)
        self._maj_indicateurs()
        self.lignes.bind("<Configure>", self._maj_scrollregion)
        self.canvas.bind("<Configure>", self._adapter_largeur)
        self.canvas.bind("<MouseWheel>", self._molette)
        self.canvas.bind("<Button-4>", lambda _e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda _e: self.canvas.yview_scroll(1, "units"))
        self.vide_label = tk.Label(self.lignes, bg=BG, fg=MUTED,
                                   text="Aucun processus Ziskbit détecté.",
                                   font=("Segoe UI", 10))
        self.vide_label.pack(anchor="w", padx=8, pady=12)

        tk.Label(self, textvariable=self.statut_var, bg=BG, fg=MUTED,
                 anchor="w", font=("Segoe UI", 9)).grid(
                     row=3, column=0, sticky="we", padx=12, pady=(6, 10))

    def _maj_scrollregion(self, _event=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except tk.TclError:
            pass

    def _molette(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _positionner_entete(self, etroit):
        cadre = self.entete_colonnes
        for colonne in range(6):
            cadre.grid_columnconfigure(colonne, weight=0)
        if etroit:
            cadre.grid_columnconfigure(0, weight=1)
            self.entetes["nom"].grid(row=0, column=0, sticky="we", padx=(0, 6))
            self.entetes["pid"].grid(row=0, column=1, sticky="e", padx=4)
            self.entetes["ram"].grid(row=0, column=2, sticky="e", padx=4)
            self.entetes["cpu"].grid(row=0, column=3, sticky="e", padx=4)
            self.entetes["type"].grid(row=1, column=0, columnspan=2,
                                      sticky="w", pady=(4, 0))
        else:
            cadre.grid_columnconfigure(0, weight=2)
            cadre.grid_columnconfigure(1, weight=1)
            self.entetes["nom"].grid(row=0, column=0, sticky="we", padx=(0, 8))
            self.entetes["type"].grid(row=0, column=1, sticky="we", padx=4)
            self.entetes["pid"].grid(row=0, column=2, sticky="e", padx=4)
            self.entetes["ram"].grid(row=0, column=3, sticky="e", padx=4)
            self.entetes["cpu"].grid(row=0, column=4, sticky="e", padx=4)

    def changer_tri(self, colonne):
        if colonne not in COLONNES_TRI:
            return
        if self.tri_colonne == colonne:
            self.tri_sens = "asc" if self.tri_sens == "desc" else "desc"
        else:
            self.tri_colonne = colonne
            self.tri_sens = "asc"
        self._maj_indicateurs()
        self.actualiser()

    def _maj_indicateurs(self):
        for colonne, label in self.entetes.items():
            texte = COLONNES_TRI[colonne]
            actif = colonne == self.tri_colonne
            if actif:
                texte += " ▲" if self.tri_sens == "asc" else " ▼"
            label.configure(text=texte, fg=ACCENT if actif else MUTED)

    def _adapter_largeur(self, event=None):
        try:
            largeur = max(320, self.canvas.winfo_width() - 24)
        except tk.TclError:
            return
        if largeur == self._largeur_courante:
            return
        self._largeur_courante = largeur
        self.canvas.itemconfigure(self.canvas_window, width=largeur)
        self.note.configure(wraplength=largeur)
        self._positionner_entete(largeur < 760)
        for ligne in self._lignes.values():
            self._positionner_ligne(ligne, largeur < 760)
            ligne["cmdline"].configure(wraplength=max(240, largeur - 20))
        self._maj_scrollregion()

    def _positionner_ligne(self, ligne, etroit):
        cadre = ligne["frame"]
        for colonne in range(6):
            cadre.grid_columnconfigure(colonne, weight=0)
        if etroit:
            cadre.grid_columnconfigure(0, weight=1)
            ligne["nom"].grid(row=0, column=0, sticky="we", padx=(0, 6))
            ligne["pid"].grid(row=0, column=1, sticky="e", padx=4)
            ligne["ram"].grid(row=0, column=2, sticky="e", padx=4)
            ligne["cpu"].grid(row=0, column=3, sticky="e", padx=4)
            ligne["type"].grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
            ligne["actions"].grid(row=1, column=2, columnspan=2, sticky="e", pady=(4, 0))
            ligne["cmdline"].grid(row=2, column=0, columnspan=4, sticky="we", pady=(4, 0))
        else:
            cadre.grid_columnconfigure(0, weight=2)
            cadre.grid_columnconfigure(1, weight=1)
            ligne["nom"].grid(row=0, column=0, sticky="we", padx=(0, 8))
            ligne["type"].grid(row=0, column=1, sticky="we", padx=4)
            ligne["pid"].grid(row=0, column=2, sticky="e", padx=4)
            ligne["ram"].grid(row=0, column=3, sticky="e", padx=4)
            ligne["cpu"].grid(row=0, column=4, sticky="e", padx=4)
            ligne["actions"].grid(row=0, column=5, sticky="e")
            ligne["cmdline"].grid(row=1, column=0, columnspan=6, sticky="we", pady=(4, 0))

    def _creer_ligne(self, processus):
        cle = processus["cle"]
        cadre = tk.Frame(self.lignes, bg=CARTE, highlightthickness=1,
                         highlightbackground=LINE, padx=8, pady=6)
        ligne = {"frame": cadre, "process": processus, "cle": cle}
        for cle_champ in ("nom", "type", "pid", "ram", "cpu", "cmdline"):
            ligne[cle_champ] = tk.Label(cadre, bg=CARTE, fg=TEXT,
                                        anchor="w", justify="left",
                                        font=("Segoe UI", 9))
        ligne["nom"].configure(font=("Segoe UI Semibold", 10))
        ligne["type"].configure(fg=MUTED)
        ligne["pid"].configure(fg=MUTED)
        ligne["ram"].configure(fg=ACCENT)
        ligne["cpu"].configure(fg=MUTED)
        ligne["cmdline"].configure(fg=MUTED)
        actions = tk.Frame(cadre, bg=CARTE)
        ligne["actions"] = actions
        if processus.get("service") in SERVICES_SUPERVISES:
            choix = (("Redémarrer", "redemarrer", False),
                     ("Arrêter", "arreter", True))
        else:
            choix = (("Redémarrer", "redemarrer", False),
                     ("Tuer", "tuer", True))
        for texte, action, danger in choix:
            tk.Button(
                actions, text=texte,
                command=lambda cle=cle, action=action: self.demander_action(
                    self._lignes[cle]["process"], action),
                bg=DANGER if danger else ACCENT, fg="#ffffff",
                activebackground=DANGER if danger else ACCENT,
                activeforeground="#ffffff", relief="flat", padx=6, pady=2,
                font=("Segoe UI", 8), cursor="hand2").pack(side="left", padx=(4, 0))
        self._maj_ligne(ligne, processus)
        return ligne

    def _maj_ligne(self, ligne, processus):
        ligne["process"] = processus
        ligne["nom"].configure(text=str(processus.get("nom") or ""))
        type_texte = str(processus.get("type") or "")
        if processus.get("partage"):
            type_texte += " · PID partagé"
        ligne["type"].configure(text=type_texte)
        ligne["pid"].configure(text=str(processus.get("pid") or ""))
        ligne["ram"].configure(text="%s Mo" % processus.get("ram_mo", 0))
        try:
            cpu = float(processus.get("cpu") or 0.0)
        except (TypeError, ValueError):
            cpu = 0.0
        ligne["cpu"].configure(text="%.1f %%" % cpu)
        ligne["cmdline"].configure(text=str(processus.get("cmdline") or ""))

    def _remplir_lignes(self, processus):
        voulus = {p["cle"]: p for p in processus}
        for cle in list(self._lignes):
            if cle not in voulus:
                self._lignes.pop(cle)["frame"].destroy()
        for p in processus:
            cle = p["cle"]
            if cle in self._lignes:
                self._maj_ligne(self._lignes[cle], p)
            else:
                self._lignes[cle] = self._creer_ligne(p)
        ordre = [p["cle"] for p in processus]
        if ordre != self._ordre:
            for ligne in self._lignes.values():
                ligne["frame"].pack_forget()
            for p in processus:
                self._lignes[p["cle"]]["frame"].pack(fill="x", expand=True, pady=(0, 6))
            self._ordre = ordre
        if processus:
            self.vide_label.pack_forget()
        else:
            self.vide_label.pack(anchor="w", padx=8, pady=12)
        self._largeur_courante = None
        self._adapter_largeur()

    def actualiser(self):
        if self._ferme or self._action_en_cours:
            return
        processus = ram_globale.processus_ziskbit()
        if processus is None:
            self.total_var.set("RAM totale : indisponible")
            self.statut_var.set("psutil est indisponible ; liste actualisable plus tard.")
            self._remplir_lignes([])
            return
        lignes, total = construire_lignes(processus, self.tri_colonne, self.tri_sens)
        self.total_var.set("RAM totale : %d Mo · %d processus" % (total, len(processus)))
        self._remplir_lignes(lignes)
        self.statut_var.set("Mis à jour à %s" % time.strftime("%H:%M:%S"))

    def _tick(self):
        if self._ferme:
            return
        if not self._action_en_cours:
            self.actualiser()
        self.after(1500, self._tick)

    def _poser_ui(self, callback):
        self._file_ui.put(callback)

    def _poll_ui(self):
        if self._ferme:
            return
        try:
            while True:
                try:
                    callback = self._file_ui.get_nowait()
                except queue.Empty:
                    break
                callback()
        except tk.TclError:
            return
        self.after(100, self._poll_ui)

    def demander_action(self, processus, action):
        if self._action_en_cours:
            self.statut_var.set("Une action est déjà en cours.")
            return
        service = processus.get("service")
        confirmation = (action == "tuer" or
                        (action == "redemarrer" and service not in SERVICES_SUPERVISES))
        if confirmation:
            # Bloque aussi le refresh pendant la boîte de dialogue modale.
            self._action_en_cours = True
            try:
                if action == "tuer":
                    message = "Tuer définitivement %s (PID %s) et ses enfants ?" % (
                        processus.get("nom") or "ce processus", processus.get("pid"))
                else:
                    message = ("Redémarrer %s ? L'ancien processus sera arrêté, puis sa "
                               "commande sera relancée avec pythonw.") % (
                                   processus.get("nom") or "ce processus")
                confirme = messagebox.askyesno(
                    "Confirmer l'action Ziskbit", message,
                    icon="warning", parent=self)
            except Exception:
                self._action_en_cours = False
                raise
            if not confirme:
                self._action_en_cours = False
                return
        self._action_en_cours = True
        self.statut_var.set("Action en cours…")
        threading.Thread(target=self._travail_action, args=(processus, action),
                         daemon=True).start()

    def _travail_action(self, processus, action):
        try:
            resultat = realiser_action(processus, action)
            erreur = None
        except Exception as exc:
            resultat = None
            erreur = exc
        self._poser_ui(lambda: self._action_terminee(resultat, erreur))

    def _action_terminee(self, resultat, erreur):
        if self._ferme:
            return
        self._action_en_cours = False
        if erreur is not None:
            texte = erreurs.court(erreur)
            self.statut_var.set("Échec : " + texte)
            messagebox.showerror("Gestionnaire des tâches", texte, parent=self)
        else:
            self.statut_var.set(str(resultat))
        self.actualiser()

    def fermer(self):
        self._ferme = True
        geometrie_volets.sauvegarder(self, "gestionnaire_taches")
        self.destroy()


def main():
    GestionnaireTaches().mainloop()


if __name__ == "__main__":
    main()
