# -*- coding: utf-8 -*-
"""Panneau Home Assistant Ziskbit — connexion, états, scènes et scripts.

Fenêtre native responsive, indépendante des moteurs Tuya/MIDI. Le formulaire
enregistre la configuration locale après sauvegarde ; les appels réseau sont
exécutés dans des threads daemon et le jeton n'est jamais affiché.
"""

from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import ttk

try:
    from . import erreurs, ui_commun as ui
    from .home_assistant_client import (
        HomeAssistantError,
        chemin_config_par_defaut,
        client_depuis_config,
        config_formulaire,
        enregistrer_config,
    )
except ImportError:  # Exécution directe depuis Ziskbit/apps
    import erreurs
    import ui_commun as ui
    from home_assistant_client import (
        HomeAssistantError,
        chemin_config_par_defaut,
        client_depuis_config,
        config_formulaire,
        enregistrer_config,
    )


# Palette nuit locale : les autres volets conservent leur thème clair.
FOND = "#10121c"
CARTE = "#232838"
CHAMP = "#2a3145"
TEXTE = "#e8eaf2"
ATTENUE = "#9aa3b8"
ACCENT = "#7c8bff"
VERT = "#3fbf8f"
DANGER = "#f0798f"
FILET = "#363e55"
OMBRE = "#0b0d14"


def filtrer_etats(etats, domaine=None, recherche=""):
    """Filtre local les états sans exposer les attributs techniques."""
    recherche = str(recherche or "").strip().casefold()
    resultat = []
    for etat in etats or []:
        if not isinstance(etat, dict):
            continue
        entity_id = str(etat.get("entity_id", ""))
        if domaine and entity_id.split(".", 1)[0] != domaine:
            continue
        texte = (entity_id + " " + str(etat.get("state", ""))).casefold()
        if recherche and recherche not in texte:
            continue
        resultat.append(etat)
    return resultat


def resume_etat(etat):
    """Une ligne lisible, sans recopier les attributs potentiellement sensibles."""
    return "{} — {}".format(etat.get("entity_id", ""), etat.get("state", ""))


def parse_variables_texte(texte):
    """Convertit les variables JSON du panneau en objet, sans message brut."""
    if not str(texte or "").strip():
        return {}
    try:
        donnees = json.loads(texte)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Variables JSON invalides.") from None
    if not isinstance(donnees, dict):
        raise ValueError("Les variables JSON doivent être un objet.")
    return donnees


class VoletHomeAssistant:
    def __init__(self, root):
        self.root = root
        self.ferme = False
        self._client = None
        self._events = queue.Queue()
        self._occupation = False
        self._etats = []
        self._config_chemin = chemin_config_par_defaut()
        largeur = min(1000, max(680, root.winfo_screenwidth() - 80))
        hauteur = min(700, max(520, root.winfo_screenheight() - 100))
        ui.preparer_fenetre(
            root, "Ziskbit · Home Assistant", "ziskbit-home-assistant.ico",
            "Ziskbit.HomeAssistant", taille="{}x{}".format(largeur, hauteur),
            minsize=(640, 500),
        )
        root.configure(bg=FOND)
        self._style_nuit()
        root.protocol("WM_DELETE_WINDOW", self.fermer)
        self._construire()
        self._charger_formulaire()
        root.after(150, self._demarrage)
        root.after(100, self._traiter_events)

    def _style_nuit(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            return
        style.configure(
            "HA.TNotebook", background=FOND, bordercolor=FILET,
            lightcolor=FOND, darkcolor=FOND,
        )
        style.configure(
            "HA.TNotebook.Tab", background=CHAMP, foreground=ATTENUE,
            padding=(14, 8), font=("Segoe UI", 9),
        )
        style.map(
            "HA.TNotebook.Tab",
            background=[("selected", ACCENT), ("active", "#35405a")],
            foreground=[("selected", FOND), ("active", TEXTE)],
        )
        style.configure(
            "HA.Vertical.TScrollbar", background=CHAMP, troughcolor=FOND,
            bordercolor=FILET, arrowcolor=TEXTE, lightcolor=FILET, darkcolor=FILET,
        )
        style.map("HA.Vertical.TScrollbar", background=[("active", ACCENT)])

    @staticmethod
    def _fluide(label, marge=0):
        label.bind(
            "<Configure>",
            lambda event: label.configure(wraplength=max(180, event.width - marge)),
        )

    @staticmethod
    def _entree(parent, variable, show=None, width=None):
        options = {
            "textvariable": variable, "bg": CHAMP, "fg": TEXTE,
            "insertbackground": TEXTE, "selectbackground": ACCENT,
            "selectforeground": FOND, "relief": "flat", "bd": 0,
            "highlightbackground": FILET, "highlightthickness": 1,
            "font": ("Segoe UI", 10),
        }
        if show:
            options["show"] = show
        if width:
            options["width"] = width
        return tk.Entry(parent, **options)

    def _construire(self):
        entete = tk.Frame(self.root, bg=FOND)
        entete.pack(fill="x", padx=22, pady=(18, 10))
        titres = tk.Frame(entete, bg=FOND)
        titres.pack(side="left", fill="x", expand=True)
        tk.Label(
            titres, text="Home Assistant", bg=FOND, fg=TEXTE,
            font=("Segoe UI Semibold", 22),
        ).pack(anchor="w")
        tk.Label(
            titres, text="Centre de contrôle domotique", bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 0))
        self.resume_var = tk.StringVar(value="États, scènes et scripts au même endroit")
        tk.Label(
            titres, textvariable=self.resume_var, bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(5, 0))
        tk.Label(
            titres, text="Phase de test : Bureau uniquement", bg=FOND, fg=ACCENT,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(3, 0))
        self.statut_var = tk.StringVar(value="Configuration à vérifier…")
        self.label_statut = tk.Label(
            entete, textvariable=self.statut_var, bg=CHAMP, fg=ATTENUE,
            font=("Segoe UI", 9), padx=12, pady=7, wraplength=280,
            justify="right",
        )
        self.label_statut.pack(side="right", anchor="e", padx=(12, 0))

        pied = tk.Label(
            self.root, bg=FOND, fg=ATTENUE, font=("Segoe UI", 8),
            text="Configuration locale : %LOCALAPPDATA%\\Ziskbit\\home-assistant.json — le jeton reste masqué et une sauvegarde est créée avant modification.",
        )
        pied.pack(side="bottom", fill="x", padx=22, pady=(0, 12))
        self._fluide(pied, marge=4)
        self._construire_onglets()

    def _construire_connexion(self, parent):
        onglet = tk.Frame(parent, bg=FOND)
        self.onglets.add(onglet, text="Connexion")
        canvas = tk.Canvas(onglet, bg=FOND, highlightthickness=0, bd=0)
        defilement = ttk.Scrollbar(
            onglet, orient="vertical", command=canvas.yview,
            style="HA.Vertical.TScrollbar",
        )
        defilement.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=defilement.set)
        cadre = tk.Frame(canvas, bg=FOND)
        fenêtre = canvas.create_window((0, 0), window=cadre, anchor="nw")

        def adapter_largeur(event):
            canvas.itemconfigure(fenêtre, width=max(1, event.width))

        def maj_region(_event=None):
            region = canvas.bbox("all")
            if region:
                canvas.configure(scrollregion=region)

        def molette(event):
            canvas.yview_scroll(int(-event.delta / 120), "units")

        cadre.bind("<Configure>", maj_region)
        canvas.bind("<Configure>", adapter_largeur)
        canvas.bind("<MouseWheel>", molette)
        cadre.bind("<MouseWheel>", molette)
        carte = ui.RoundedPanel(
            cadre, fill=CARTE, pad=18, radius=22, line=FILET, ombre=OMBRE,
        )
        carte.pack(fill="x", padx=18, pady=18)
        contenu = carte.content
        tk.Label(
            contenu, text="Connexion locale", bg=CARTE, fg=TEXTE,
            font=("Segoe UI Semibold", 12),
        ).pack(anchor="w")
        description = tk.Label(
            contenu,
            text="Renseigne l’URL racine de Home Assistant et ton jeton. Le test ne modifie aucun équipement.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 9), wraplength=760, anchor="w",
        )
        description.pack(anchor="w", fill="x", pady=(3, 0))
        self._fluide(description, marge=4)
        formulaire = tk.Frame(contenu, bg=CARTE)
        formulaire.pack(fill="x", pady=(10, 0))

        tk.Label(
            formulaire, text="URL Home Assistant", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        self.url_var = tk.StringVar()
        self._entree(formulaire, self.url_var).pack(fill="x", ipady=5, pady=(4, 8))

        ligne_jeton = tk.Frame(formulaire, bg=CARTE)
        ligne_jeton.pack(fill="x")
        tk.Label(
            ligne_jeton, text="Jeton d’accès longue durée", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        tk.Label(
            ligne_jeton, text="laisser vide pour conserver l’existant", bg=CARTE,
            fg=ATTENUE, font=("Segoe UI", 8),
        ).pack(side="left", padx=8)
        self.token_var = tk.StringVar(value="")
        self._entree(formulaire, self.token_var, show="•").pack(
            fill="x", ipady=5, pady=(4, 8),
        )

        actions = tk.Frame(formulaire, bg=CARTE)
        actions.pack(fill="x", pady=(0, 2))
        tk.Label(
            actions, text="Délai (s)", bg=CARTE, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        self.timeout_var = tk.StringVar(value="10")
        self._entree(actions, self.timeout_var, width=7).pack(
            side="left", fill="x", padx=(6, 12),
        )
        ui.PillButton(
            actions, "Enregistrer et tester", self._enregistrer_et_test,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.PillButton(
            actions, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))
        note = tk.Label(
            contenu,
            text="Saisie masquée, aucune trace du jeton dans les erreurs. Une copie .bak est conservée avant chaque enregistrement.",
            bg=CARTE, fg=ATTENUE, font=("Segoe UI", 8), wraplength=760, anchor="w",
        )
        note.pack(anchor="w", fill="x", pady=(8, 0))
        self._fluide(note, marge=4)

    def _construire_onglets(self):
        self.onglets = ttk.Notebook(self.root, style="HA.TNotebook")
        self.onglets.pack(fill="both", expand=True, padx=18, pady=(0, 8))
        self._construire_connexion(self.onglets)
        self._construire_etats()
        self._construire_scenes()
        self._construire_scripts()

    @staticmethod
    def _liste(parent):
        cadre = tk.Frame(
            parent, bg=CARTE, highlightbackground=FILET, highlightthickness=1,
        )
        cadre.pack(fill="both", expand=True, padx=8, pady=8)
        liste = tk.Listbox(
            cadre, bg=CARTE, fg=TEXTE, selectbackground=ACCENT,
            selectforeground=FOND, font=("Segoe UI", 10), relief="flat", bd=0,
            highlightthickness=0, activestyle="none", exportselection=False,
        )
        defilement = ttk.Scrollbar(
            cadre, orient="vertical", command=liste.yview, style="HA.Vertical.TScrollbar",
        )
        liste.configure(yscrollcommand=defilement.set)
        liste.pack(side="left", fill="both", expand=True)
        defilement.pack(side="right", fill="y")
        return liste

    @staticmethod
    def _boutons(parent):
        ligne = tk.Frame(parent, bg=FOND)
        ligne.pack(fill="x", padx=8, pady=(0, 8))
        return ligne

    def _construire_etats(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="États")
        filtre = tk.Frame(onglet, bg=FOND)
        filtre.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(
            filtre, text="Filtrer", bg=FOND, fg=ATTENUE, font=("Segoe UI", 9),
        ).pack(side="left")
        self.filtre_var = tk.StringVar()
        entree = self._entree(filtre, self.filtre_var)
        entree.pack(side="left", fill="x", expand=True, padx=8, ipady=4)
        entree.bind("<KeyRelease>", lambda _e: self._remplir_etats())
        self.liste_etats = self._liste(onglet)
        boutons = self._boutons(onglet)
        ui.PillButton(
            boutons, "Actualiser les états", self.actualiser,
            variant="nuit_accent", height=34,
        ).pack(side="left")

    def _construire_scenes(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="Scènes")
        description = tk.Label(
            onglet, text="Sélectionne une scène, puis active-la une seule fois.",
            bg=FOND, fg=ATTENUE, font=("Segoe UI", 9),
        )
        description.pack(anchor="w", padx=8, pady=(8, 0))
        self.liste_scenes = self._liste(onglet)
        self.liste_scenes.bind("<Double-Button-1>", lambda _e: self._activer_scene())
        boutons = self._boutons(onglet)
        ui.PillButton(
            boutons, "Activer la scène", self._activer_scene,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.PillButton(
            boutons, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))

    def _construire_scripts(self):
        onglet = tk.Frame(self.onglets, bg=FOND)
        self.onglets.add(onglet, text="Scripts")
        variables = tk.Frame(onglet, bg=FOND)
        variables.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(
            variables, text="Variables JSON", bg=FOND, fg=ATTENUE,
            font=("Segoe UI", 9),
        ).pack(side="left")
        self.variables_var = tk.StringVar(value="{}")
        self._entree(variables, self.variables_var).pack(
            side="left", fill="x", expand=True, padx=8, ipady=4,
        )
        self.liste_scripts = self._liste(onglet)
        self.liste_scripts.bind("<Double-Button-1>", lambda _e: self._executer_script())
        boutons = self._boutons(onglet)
        ui.PillButton(
            boutons, "Exécuter le script", self._executer_script,
            variant="nuit_accent", height=34,
        ).pack(side="left")
        ui.PillButton(
            boutons, "Actualiser", self.actualiser, variant="nuit", height=34,
        ).pack(side="left", padx=(8, 0))

    def _charger_formulaire(self):
        try:
            config = config_formulaire(self._config_chemin)
        except ValueError as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        self.url_var.set(config.get("url", ""))
        self.timeout_var.set(str(config.get("timeout", 10)))
        # Le jeton existant n'est jamais recopié dans le champ ou les logs.
        self.token_var.set("")
        self.onglets.select(0 if not config.get("url") else 1)

    def _demarrage(self):
        if self.ferme:
            return
        try:
            config = config_formulaire(self._config_chemin)
        except ValueError as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        if not config.get("url"):
            self._statut("Renseigne la connexion pour commencer.", erreur=True)
            return
        self.actualiser()

    def _statut(self, texte, erreur=False):
        self.statut_var.set(texte)
        self.label_statut.config(fg=DANGER if erreur else ATTENUE)

    def _obtenir_client(self):
        if self._client is None:
            self._client = client_depuis_config(self._config_chemin)
        return self._client

    def _enregistrer_et_test(self):
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        try:
            enregistrer_config(
                self.url_var.get(), self.token_var.get(), self.timeout_var.get(),
                self._config_chemin,
            )
        except (OSError, ValueError) as exc:
            self._statut(erreurs.court(exc), erreur=True)
            return
        except Exception:
            self._statut("Configuration Home Assistant impossible à enregistrer.", erreur=True)
            return
        self._client = None
        self.token_var.set("")
        self._statut("Configuration enregistrée. Test de connexion…")
        self.actualiser()

    def actualiser(self):
        if self.ferme:
            return
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Lecture Home Assistant…")

        def travail():
            try:
                client = self._obtenir_client()
                client.disponible()
                self._events.put(("etats", client.etats()))
            except HomeAssistantError as exc:
                self._events.put(("erreur", erreurs.court(exc)))
            except (OSError, ValueError):
                self._events.put((
                    "erreur", "Renseigne ou corrige la configuration Home Assistant.",
                ))
            except Exception:
                self._events.put(("erreur", "Erreur Home Assistant inattendue."))

        threading.Thread(target=travail, daemon=True).start()

    def _remplir_etats(self):
        self.liste_etats.delete(0, "end")
        for etat in filtrer_etats(self._etats, recherche=self.filtre_var.get()):
            self.liste_etats.insert("end", resume_etat(etat))
        self._remplir_liste(self.liste_scenes, "scene")
        self._remplir_liste(self.liste_scripts, "script")
        nombre_etats = len(filtrer_etats(self._etats))
        nombre_scenes = len(filtrer_etats(self._etats, "scene"))
        nombre_scripts = len(filtrer_etats(self._etats, "script"))
        self.resume_var.set(
            "{} entités · {} scènes · {} scripts".format(
                nombre_etats, nombre_scenes, nombre_scripts,
            )
        )

    def _remplir_liste(self, liste, domaine):
        liste.delete(0, "end")
        for etat in filtrer_etats(self._etats, domaine):
            liste.insert("end", etat.get("entity_id", ""))

    def _traiter_events(self):
        if self.ferme:
            return
        try:
            while True:
                type_evenement, payload = self._events.get_nowait()
                self._occupation = False
                if type_evenement == "etats":
                    self._etats = payload
                    self._remplir_etats()
                    self._statut("{} entités lues.".format(len(payload)))
                elif type_evenement == "action_ok":
                    self._statut(payload)
                    self.root.after(600, self.actualiser)
                else:
                    self._statut(payload, erreur=True)
        except queue.Empty:
            pass
        self.root.after(100, self._traiter_events)

    def _selection(self, liste):
        selection = liste.curselection()
        if not selection:
            self._statut("Choisis d’abord une entrée dans la liste.", erreur=True)
            return None
        return liste.get(selection[0])

    def _activer_scene(self):
        entity_id = self._selection(self.liste_scenes)
        if entity_id:
            self._lancer_action("scene", entity_id)

    def _executer_script(self):
        entity_id = self._selection(self.liste_scripts)
        if not entity_id:
            return
        try:
            variables = parse_variables_texte(self.variables_var.get())
        except ValueError as exc:
            self._statut(str(exc), erreur=True)
            return
        self._lancer_action("script", entity_id, variables)

    def _lancer_action(self, type_action, entity_id, variables=None):
        if self._occupation:
            self._statut("Opération Home Assistant en cours…", erreur=True)
            return
        self._occupation = True
        self._statut("Commande Home Assistant…")

        def travail():
            try:
                client = self._obtenir_client()
                if type_action == "scene":
                    client.declencher_scene(entity_id)
                    message = "Scène {} demandée.".format(entity_id)
                else:
                    client.executer_script(entity_id, variables=variables or {})
                    message = "Script {} demandé.".format(entity_id)
                self._events.put(("action_ok", message))
            except HomeAssistantError as exc:
                self._events.put(("erreur", erreurs.court(exc)))
            except (OSError, ValueError):
                self._events.put((
                    "erreur", "Configuration ou variables Home Assistant invalides.",
                ))
            except Exception:
                self._events.put(("erreur", "Erreur Home Assistant inattendue."))

        threading.Thread(target=travail, daemon=True).start()

    def fermer(self):
        self.ferme = True
        self.root.destroy()


def main():
    root = tk.Tk()
    VoletHomeAssistant(root)
    root.mainloop()


if __name__ == "__main__":
    main()
