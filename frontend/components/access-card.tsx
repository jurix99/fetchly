"use client"

import { useState } from "react"
import { LoaderIcon, LockIcon, LogOutIcon } from "lucide-react"
import { toast } from "sonner"

import { backend, SESSION_LOST } from "@/lib/backend"
import { useAuth } from "@/components/auth-gate"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

type Action = "set" | "change" | "remove"

const SUBMIT: Record<Action, string> = {
  set: "Activer le mot de passe",
  change: "Changer le mot de passe",
  remove: "Retirer le mot de passe",
}
const DONE: Record<Action, string> = {
  set: "Mot de passe activé",
  change: "Mot de passe changé — les autres appareils sont déconnectés",
  remove: "Mot de passe retiré",
}

/** The optional password in front of the whole app (see app/auth.py). */
export function AccessCard() {
  const { auth } = useAuth()
  const [action, setAction] = useState<Action | null>(null)

  async function logout() {
    try {
      await backend.logout()
      window.dispatchEvent(new Event(SESSION_LOST))
    } catch {
      toast.error("Déconnexion impossible")
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <LockIcon className="size-4" /> Accès
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1 basis-60">
            <p className="text-sm font-medium">
              {!auth ? "État inconnu" : auth.enabled ? "Protégé par un mot de passe" : "Sans mot de passe"}
            </p>
            <p className="text-xs text-muted-foreground">
              {!auth ? (
                "Le serveur n'a pas répondu. Rechargez la page."
              ) : auth.managed_by_env ? (
                <>
                  Défini par <code>FETCHLY_PASSWORD</code> : modifiez-le dans votre configuration
                  Docker.
                </>
              ) : auth.enabled ? (
                "Demandé une fois tous les 30 jours sur chaque appareil."
              ) : (
                "Toute personne sur votre réseau peut lire, ajouter et supprimer vos contenus."
              )}
            </p>
          </div>
          {auth?.enabled ? (
            <Button size="sm" variant="outline" onClick={() => void logout()}>
              <LogOutIcon data-icon="inline-start" /> Se déconnecter
            </Button>
          ) : (
            auth && !action && (
              <Button size="sm" onClick={() => setAction("set")}>
                Définir un mot de passe
              </Button>
            )
          )}
        </div>

        {action && <PasswordForm key={action} action={action} onClose={() => setAction(null)} />}

        {auth?.enabled && !auth.managed_by_env && !action && (
          <div className="flex flex-wrap items-center gap-2 border-t pt-3">
            <Button size="sm" variant="ghost" onClick={() => setAction("change")}>
              Changer le mot de passe
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="text-destructive hover:text-destructive"
              onClick={() => setAction("remove")}
            >
              Retirer le mot de passe
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

function PasswordForm({ action, onClose }: { action: Action; onClose: () => void }) {
  const { auth, setAuth } = useAuth()
  const min = auth?.min_length ?? 8
  const [current, setCurrent] = useState("")
  const [next, setNext] = useState("")
  const [again, setAgain] = useState("")
  const [touched, setTouched] = useState({ next: false, again: false })
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  const asksCurrent = action !== "set"
  const asksNew = action !== "remove"
  const tooShort = next.length < min
  const mismatch = next !== again
  const ready = (!asksCurrent || !!current) && (!asksNew || (!tooShort && !mismatch))

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!ready) return
    setBusy(true)
    setError("")
    try {
      const res =
        action === "remove"
          ? await backend.removePassword(current)
          : await backend.setPassword(current, next)
      if (!("enabled" in res)) {
        setError(res.error || "Enregistrement impossible.")
        return
      }
      setAuth(res)
      toast.success(DONE[action])
      onClose()
    } catch {
      setError("Le serveur ne répond pas. Réessayez.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4 border-t pt-4">
      <input type="text" name="username" autoComplete="username" value="fetchly" readOnly hidden />
      {asksCurrent && (
        <PasswordField
          id="access-current"
          label="Mot de passe actuel"
          autoComplete="current-password"
          autoFocus
          value={current}
          onChange={setCurrent}
          error={error}
        />
      )}
      {asksNew && (
        <div className="grid gap-4 sm:grid-cols-2">
          <PasswordField
            id="access-new"
            label="Nouveau mot de passe"
            autoComplete="new-password"
            autoFocus={!asksCurrent}
            value={next}
            onChange={setNext}
            onBlur={() => setTouched((t) => ({ ...t, next: !!next }))}
            error={touched.next && tooShort ? `${min} caractères au minimum.` : ""}
            help={`${min} caractères au minimum.`}
          />
          <PasswordField
            id="access-again"
            label="Confirmation"
            autoComplete="new-password"
            value={again}
            onChange={setAgain}
            onBlur={() => setTouched((t) => ({ ...t, again: !!again }))}
            error={touched.again && mismatch ? "Les deux mots de passe diffèrent." : ""}
          />
        </div>
      )}
      {!asksCurrent && error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          size="sm"
          variant={action === "remove" ? "destructive" : "default"}
          disabled={busy || !ready}
        >
          {busy && <LoaderIcon className="size-4 animate-spin" />}
          {SUBMIT[action]}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onClose}>
          Annuler
        </Button>
      </div>
    </form>
  )
}

function PasswordField({
  id,
  label,
  onChange,
  error,
  help,
  ...input
}: {
  id: string
  label: string
  onChange: (value: string) => void
  error?: string
  help?: string
} & Omit<React.ComponentProps<"input">, "onChange">) {
  const note = error || help
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type="password"
        onChange={(e) => onChange(e.target.value)}
        aria-invalid={!!error}
        aria-describedby={note ? `${id}-note` : undefined}
        {...input}
      />
      {note && (
        <p
          id={`${id}-note`}
          role={error ? "alert" : undefined}
          className={error ? "text-xs text-destructive" : "text-xs text-muted-foreground"}
        >
          {note}
        </p>
      )}
    </div>
  )
}
