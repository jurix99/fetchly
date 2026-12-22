"use client"

import { createContext, useCallback, useContext, useEffect, useState } from "react"
import { LoaderIcon, ZapIcon } from "lucide-react"

import { backend, SESSION_LOST, type AuthStatus } from "@/lib/backend"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

interface AuthContextValue {
  /** null while unknown, or when the server couldn't be asked. */
  auth: AuthStatus | null
  setAuth: (status: AuthStatus) => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth must be used within AuthGate")
  return ctx
}

/**
 * Shows the login screen instead of the app when a password is set and this browser
 * has no session. The server is what refuses access (app/auth.py): this only spares
 * the user an app full of errors.
 */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [asked, setAsked] = useState(false)

  const refresh = useCallback(async () => {
    // Server unreachable: open the app, which says so itself.
    setAuth(await backend.authStatus().catch(() => null))
    setAsked(true)
  }, [])

  useEffect(() => {
    void refresh()
    window.addEventListener(SESSION_LOST, refresh)
    return () => window.removeEventListener(SESSION_LOST, refresh)
  }, [refresh])

  if (!asked) {
    return (
      <div role="status" className="grid min-h-dvh place-items-center">
        <Logo className="animate-pulse" />
        <span className="sr-only">Chargement…</span>
      </div>
    )
  }

  return (
    <AuthContext.Provider value={{ auth, setAuth }}>
      {auth?.enabled && !auth.authenticated ? <LoginScreen /> : children}
    </AuthContext.Provider>
  )
}

function Logo({ className = "" }: { className?: string }) {
  return (
    <div
      className={`flex size-10 items-center justify-center rounded-lg bg-primary text-primary-foreground ${className}`}
    >
      <ZapIcon className="size-5" />
    </div>
  )
}

function LoginScreen() {
  const { auth, setAuth } = useAuth()
  const [password, setPassword] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError("")
    try {
      const res = await backend.login(password)
      if ("enabled" in res) setAuth(res)
      else setError(res.error || "Connexion impossible.")
    } catch {
      setError("Le serveur ne répond pas. Réessayez.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <div className="flex w-full max-w-sm flex-col items-center gap-5">
        <Logo />
        <h1 className="text-lg font-semibold tracking-tight">Fetchly</h1>
        <Card className="w-full">
          <CardContent>
            <form onSubmit={submit} className="flex flex-col gap-4">
              {/* Password managers file an entry under a user name: give them one. */}
              <input type="text" name="username" autoComplete="username" value="fetchly" readOnly hidden />
              <div className="flex flex-col gap-2">
                <Label htmlFor="password">Mot de passe</Label>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  autoFocus
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-invalid={!!error}
                  aria-describedby={error ? "password-error" : undefined}
                />
                {error && (
                  <div id="password-error" role="alert" className="flex flex-col gap-1 text-xs">
                    <p className="text-destructive">{error}</p>
                    <p className="text-muted-foreground">
                      {auth?.managed_by_env ? (
                        <>
                          Oublié ? Il est défini par <code>FETCHLY_PASSWORD</code> dans votre
                          configuration Docker.
                        </>
                      ) : (
                        <>
                          Oublié ? Supprimez <code>auth.json</code> du dossier <code>config</code>,
                          puis redémarrez Fetchly.
                        </>
                      )}
                    </p>
                  </div>
                )}
              </div>
              <Button type="submit" disabled={busy || !password}>
                {busy && <LoaderIcon className="size-4 animate-spin" />}
                Se connecter
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </main>
  )
}
