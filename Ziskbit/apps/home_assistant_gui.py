# -*- coding: utf-8 -*-
"""Panneau Home Assistant Ziskbit — états, scènes et scripts.

Fenêtre native responsive, indépendante des moteurs Tuya/MIDI. Les appels réseau
sont exécutés dans des threads daemon et les erreurs affichées sont volontairement
courtes : le jeton de configuration ne transite jamais dans l'interface.
"""

from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import ttk

try:
    from . import erreurs, ui_commun as ui
    from .home_assistant_client import HomeAssistantError, client_depuis_config
except ImportError:  # Exécution directe depuis Ziskbit/apps
    import erreurs
    import ui_commun as ui
    from home_assistant_client import HomeAssistantError, client_depuis_config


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
        ui.preparer_fenetre(
            root, "Ziskbit · Home Assistant", "ziskbit-home-assistant.ico",
            "Ziskbit.HomeAssistant", taille="900x620", minsize=(560, 420),
        )
        root.protocol("WM_DELETE_WINDOW", self.fermer)
        entete = ui.entete(root, "Home Assistant", "Connexion, états, scènes et scripts")
        self.statut_var = tk.StringVar(value="Connexion à vérifier…")
        self.label_statut = tk.Label(
            entete, textvariable=self.statut_var, bg=ui.FOND, fg=ui.ATTENUE,
            font=ui.F_SOUS_TITRE,
        )
        self.label_statut.pack(side="right", anchor="e")
        self._construire_connexion()
        self._construire_onglets()
        ui.pied_de_page(
            root,
            "Configuration locale : %LOCALAPPDATA%\\Ziskbit\\home-assistant.json — ne pas partager le jeton.",
        )
        root.after(150, self.actualiser)
        root.after(100, self._traiter_events)

    def _construire_connexion(self):
        carte = ui.RoundedPanel(self.root)
        carte.pack(fill="x", padx=18, pady=(4, 0))
        contenu = carte.content
        ligne = tk.Frame(contenu, bg=ui.CARTE)
        ligne.pack(fill="x")
        ui.bouton(ligne, "Tester la connexion", self.actualiser, "principal")
        ui.bouton(ligne, "Actualiser les données", self.actualiser, "secondaire")
        tk.Label(
            contenu, bg=ui.CARTE, fg=ui.ATTENUE, font=ui.F_PETIT,
            text="Les états et les actions passent par le client HA isolé. Aucun moteur legacy n’est modifié.",
        ).pack(anchor="w", pady=(8, 0))

    def _construire_onglets(self):
        self.onglets = ttk.Notebook(self.root)
        self.onglets.pack(fill="both", expand=True, padx=18, pady=8)
        self._construire_etats()
        self._construire_scenes()
        self._construire_scripts()

    @staticmethod
    def _liste(parent):
        cadre = tk.Frame(parent, bg=ui.FOND)
        cadre.pack(fill="both", expand=True, padx=8, pady=8)
        liste = tk.Listbox(
            cadre, font=("Segoe UI", 10), activestyle="none", exportselection=False,
        )
        defilement = ttk.Scrollbar(cadre, orient="vertical", command=liste.yview)
        liste.configure(yscrollcommand=defilement.set)
        liste.pack(side="left", fill="both", expand=True)
        defilement.pack(side="right", fill="y")
        return liste

    @staticmethod
    def _boutons(parent):
        ligne = tk.Frame(parent, bg=ui.FOND)
        ligne.pack(fill="x", padx=8, pady=(0, 8))
        return ligne

    def _construire_etats(self):
        onglet = tk.Frame(self.onglets, bg=ui.FOND)
        self.onglets.add(onglet, text="États")
        filtre = tk.Frame(onglet, bg=ui.FOND)
        filtre.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(filtre, text="Filtrer", bg=ui.FOND, fg=ui.ATTENUE, font=ui.F_PETIT).pack(side="left")
        self.filtre_var = tk.StringVar()
        entree = tk.Entry(filtre, textvariable=self.filtre_var, font=("Segoe UI", 10))
        entree.pack(side="left", fill="x", expand=True, padx=8)
        entree.bind("<KeyRelease>", lambda _e: self._remplir_etats())
        self.liste_etats = self._liste(onglet)
        boutons = self._boutons(onglet)
        ui.bouton(boutons, "Actualiser", self.actualiser, "principal")

    def _construire_scenes(self):
        onglet = tk.Frame(self.onglets, bg=ui.FOND)
        self.onglets.add(onglet, text="Scènes")
        self.liste_scenes = self._liste(onglet)
        boutons = self._boutons(onglet)
        ui.bouton(boutons, "Activer la scène", self._activer_scene, "vert")
        ui.bouton(boutons, "Actualiser", self.actualiser, "secondaire")

    def _construire_scripts(self):
        onglet = tk.Frame(self.onglets, bg=ui.FOND)
        self.onglets.add(onglet, text="Scripts")
        variables = tk.Frame(onglet, bg=ui.FOND)
        variables.pack(fill="x", padx=8, pady=(8, 0))
        tk.Label(
            variables, text="Variables JSON", bg=ui.FOND, fg=ui.ATTENUE, font=ui.F_PETIT,
        ).pack(side="left")
        self.variables_var = tk.StringVar(value="{}")
        tk.Entry(variables, textvariable=self.variables_var, font=("Consolas", 10)).pack(
            side="left", fill="x", expand=True, padx=8,
        )
        self.liste_scripts = self._liste(onglet)
        boutons = self._boutons(onglet)
        ui.bouton(boutons, "Exécuter le script", self._executer_script, "vert")
        ui.bouton(boutons, "Actualiser", self.actualiser, "secondaire")

    def _statut(self, texte, erreur=False):
        self.statut_var.set(texte)
        self.label_statut.config(fg=ui.DANGER if erreur else ui.ATTENUE)

    def _obtenir_client(self):
        if self._client is None:
            self._client = client_depuis_config()
        return self._client

    def actualiser(self):
        if self.ferme:
            return
        if self._occupation:
            self._statut("Opération Home Assistant en cours…")
            return
        self._occupation = True
        self._statut("Lecture Home Assistant…")

        def travail():
            try:
                client = self._obtenir_client()
                client.disponible()
                self._events.put(("etats", client.etats()))
            except HomeAssistantError as exc:
                self._events.put(("erreur", str(exc)))
            except (OSError, ValueError):
                self._events.put(("erreur", "Configuration Home Assistant invalide."))
            except Exception:
                self._events.put(("erreur", "Erreur Home Assistant inattendue."))

        threading.Thread(target=travail, daemon=True).start()

    def _remplir_etats(self):
        self.liste_etats.delete(0, "end")
        for etat in filtrer_etats(self._etats, recherche=self.filtre_var.get()):
            self.liste_etats.insert("end", resume_etat(etat))
        self._remplir_liste(self.liste_scenes, "scene")
        self._remplir_liste(self.liste_scripts, "script")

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
            self._statut("Opération Home Assistant en cours…")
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
                self._events.put(("erreur", str(exc)))
            except (OSError, ValueError):
                self._events.put(("erreur", "Configuration ou variables Home Assistant invalides."))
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
