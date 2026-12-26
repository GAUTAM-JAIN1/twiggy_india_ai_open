"use client";

import { useState, useEffect, useRef } from "react";
import { ApiError } from "@/lib/api";
import { Shield, Sparkles, UserCheck, X } from "lucide-react";
import { ALLERGEN_OPTIONS, CITY_OPTIONS, DIET_META } from "@/lib/format";
import type { DietType, EvalTokenRequest, UserProfile } from "@/lib/types";

type ModalTab = "persona" | "edit" | "login" | "signup";

interface ProfileModalProps {
  open: boolean;
  user: UserProfile | null;
  dismissible: boolean;
  online?: boolean;
  retryHealth: () => void;
  onClose: () => void;
  onLogout: () => void;
  onCreatePersona: (req: EvalTokenRequest) => Promise<void>;
  onUpdateProfile: (patch: {
    name: string;
    address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    default_budget: number;
  }) => Promise<void>;
  onLogin: (email: string, password: string) => Promise<void>;
  onSignup: (payload: {
    email: string;
    password: string;
    name: string;
    address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    default_budget: number;
  }) => Promise<void>;
}

const PRESETS: Array<{ label: string; desc: string; req: EvalTokenRequest }> = [
  {
    label: "Jain + Peanut Allergy",
    desc: "Jain meals without peanuts · ₹500",
    req: {
      diet: "jain",
      allergens: ["peanuts"],
      city: "Bengaluru",
      budget: 500,
    },
  },
  {
    label: "Veg + Dairy-Free",
    desc: "Vegetarian without dairy · ₹650",
    req: { diet: "veg", allergens: ["dairy"], city: "Mumbai", budget: 650 },
  },
  {
    label: "Non-Veg Party Mode",
    desc: "₹3,000 budget · Confirm twice over ₹2,000",
    req: { diet: "nonveg", allergens: [], city: "Hyderabad", budget: 3000 },
  },
  {
    label: "Eggetarian Shellfish-Free",
    desc: "Vegetarian and eggs · ₹550",
    req: {
      diet: "eggetarian",
      allergens: ["shellfish"],
      city: "Delhi",
      budget: 550,
    },
  },
];

export function ProfileModal({
  open,
  user,
  dismissible,
  online,
  retryHealth,
  onClose,
  onLogout,
  onCreatePersona,
  onUpdateProfile,
  onLogin,
  onSignup,
}: ProfileModalProps) {
  const [tab, setTab] = useState<ModalTab>(user ? "edit" : "persona");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [connectionFailed, setConnectionFailed] = useState(false);
  const [retrying, setRetrying] = useState(false);

  function retryConnection() {
    setConnectionFailed(false);
    setRetrying(true);
    retryHealth();
  }

  // Profile / Persona state
  const [name, setName] = useState(user?.name || "Aarav Sharma");
  const [address, setAddress] = useState(user?.address ?? "");
  const [city, setCity] = useState(user?.city || "Bengaluru");
  const [diet, setDiet] = useState<DietType>(user?.diet || "veg");
  const [allergens, setAllergens] = useState<string[]>(
    user?.allergens || ["peanuts"],
  );
  const [budget, setBudget] = useState(user?.default_budget || 500);

  // Auth state
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const panel = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    if (dismissible) el.showModal();
    else el.show();
    return () => el.close();
  }, [open, dismissible]);
  if (!open) return null;

  const validBudget =
    Number.isInteger(budget) &&
    budget >= (tab === "persona" ? 1 : 50) &&
    budget <= 100000;

  const toggleAllergen = (item: string) => {
    setAllergens((prev) =>
      prev.includes(item)
        ? prev.filter((x) => x !== item)
        : [...prev, item].sort(),
    );
  };

  const runAction = async (fn: () => Promise<void>) => {
    setError(null);
    setConnectionFailed(false);
    setRetrying(false);
    setLoading(true);
    try {
      await fn();
      onClose();
    } catch (err) {
      if (
        err instanceof TypeError ||
        (err instanceof Error && err.name === "TimeoutError") ||
        (err instanceof ApiError && [502, 503, 504].includes(err.status))
      ) {
        setConnectionFailed(true);
      } else {
        setError(err instanceof Error ? err.message : "Operation failed");
      }
    } finally {
      setLoading(false);
    }
  };

  const availableTabs: Array<{ id: ModalTab; label: string }> = [
    ...(user ? [{ id: "edit" as const, label: "Edit Profile" }] : []),
    { id: "persona", label: "Test Persona" },
    { id: "login", label: "Sign In" },
    { id: "signup", label: "Create Account" },
  ];

  return (
    <dialog
      className={dismissible ? "profile" : "profile access"}
      ref={panel}
      aria-label="Profile and preferences"
      onCancel={onClose}
    >
      <div className="w-full max-w-lg overflow-hidden rounded-3xl border border-[#eae1d5] bg-[#ffffff]">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[#eae1d5] bg-[#faf6f0] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            {user ? <Shield /> : <span className="mark" />}
            <div>
              <h2 className="text-[14px] font-semibold text-[#1c1714]">
                {user ? "Profile & Test Personas" : "Twiggy Genie"}
              </h2>
              <p className="text-[10px] uppercase tracking-wider text-[#6B5E54]">
                Your food preferences
              </p>
            </div>
          </div>
          {dismissible && (
            <button
              type="button"
              aria-label="Close profile"
              onClick={onClose}
              className="rounded p-1 text-[#6B5E54] hover:bg-[#fffaf4] hover:text-[#1c1714]"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {(connectionFailed || (!user && !online) || retrying) && (
          <div role="status" className="px-5 py-2 text-sm">
            {connectionFailed || online === false ? (
              <>Couldn’t reach Genie. <button type="button" className="underline" onClick={retryConnection}>Retry</button></>
            ) : online ? "Connected. Submit again to continue." : "Connecting to Genie… The server may take a minute to start."}
          </div>
        )}
        {!user && typeof window !== "undefined" && location.hash.startsWith("#group=") && (
          <div className="px-5 py-2 text-sm">Group invite · Choose your food preferences below or sign in to join.</div>
        )}
        {/* Tabs */}
        <div className="flex border-b border-[#eae1d5] bg-[#faf6f0]/50 px-5">
          {availableTabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                setTab(t.id);
                setError(null);
              }}
              className={`mr-3 border-b-2 py-2.5 text-[12px] font-medium transition-colors ${
                tab === t.id
                  ? "border-[#ff5a1f] text-[#1c1714]"
                  : "border-transparent text-[#6B5E54] hover:text-[#1c1714]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="max-h-[70dvh] overflow-y-auto p-5">
          {error && (
            <div className="mb-4 rounded border border-[#EF4444]/40 bg-[#EF4444]/10 px-3 py-2 text-[11.5px] text-[#b21643]">
              {error}
            </div>
          )}

          {tab === "persona" && (
            <div className="space-y-4">
              <div>
                <div className="mb-2 flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-[#6B5E54]">
                  <Sparkles className="h-3 w-3 text-[#c74008]" />
                  <span>Try a test persona</span>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {PRESETS.map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      disabled={loading}
                      onClick={() =>
                        runAction(() => onCreatePersona(preset.req))
                      }
                      className="rounded-xl border border-[#eae1d5] bg-[#fffaf4] p-2.5 text-left transition-colors hover:border-[#ff5a1f]/50 hover:bg-[#fff0de] disabled:opacity-50"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[12px] font-semibold text-[#1c1714]">
                          {preset.label}
                        </span>
                        <span className="text-[10px] text-[#c74008]">
                          {preset.req.city}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] leading-snug text-[#6B5E54]">
                        {preset.desc}
                      </p>
                    </button>
                  ))}
                </div>
              </div>

              <div className="border-t border-[#eae1d5] pt-4">
                <div className="mb-3 text-[10px] uppercase tracking-wider text-[#6B5E54]">
                  Or choose your own preferences
                </div>
                <ProfileFields
                  showName={false}
                  name={name}
                  setName={setName}
                  city={city}
                  setCity={setCity}
                  diet={diet}
                  setDiet={setDiet}
                  allergens={allergens}
                  toggleAllergen={toggleAllergen}
                  budget={budget}
                  setBudget={setBudget}
                />
                <button
                  type="button"
                  disabled={loading || !validBudget}
                  onClick={() =>
                    runAction(() =>
                      onCreatePersona({
                        diet,
                        allergens,
                        city,
                        budget,
                      }),
                    )
                  }
                  className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-[#ff5a1f] py-2 text-[12.5px] font-semibold text-white transition-colors hover:bg-[#EA580C] disabled:opacity-50"
                >
                  <UserCheck className="h-4 w-4" />
                  <span>
                    {loading
                      ? "Getting ready…"
                      : "Start with these preferences"}
                  </span>
                </button>
              </div>
            </div>
          )}

          {tab === "edit" && user && (
            <div>
              <ProfileFields
                showName
                address={address}
                setAddress={setAddress}
                name={name}
                setName={setName}
                city={city}
                setCity={setCity}
                diet={diet}
                setDiet={setDiet}
                allergens={allergens}
                toggleAllergen={toggleAllergen}
                budget={budget}
                setBudget={setBudget}
              />
              <button
                type="button"
                disabled={loading || !validBudget}
                onClick={() =>
                  runAction(() =>
                    onUpdateProfile({
                      name,
                      address: address.trim(),
                      city,
                      diet,
                      allergens,
                      default_budget: budget,
                    }),
                  )
                }
                className="mt-4 w-full rounded-xl bg-[#ff5a1f] py-2 text-[12.5px] font-semibold text-white transition-colors hover:bg-[#EA580C] disabled:opacity-50"
              >
                {loading ? "Saving..." : "Save changes"}
              </button>
              <button className="w-full mt-4 text-sm" onClick={onLogout}>
                Sign out
              </button>
            </div>
          )}

          {(tab === "login" || tab === "signup") && (
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (tab === "login") {
                  void runAction(() => onLogin(email, password));
                } else {
                  void runAction(() =>
                    onSignup({
                      email,
                      password,
                      name,
                      address: address.trim(),
                      city,
                      diet,
                      allergens,
                      default_budget: budget,
                    }),
                  );
                }
              }}
            >
              <div>
                <label className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
                  Email
                </label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="engineer@twiggy.in"
                  className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-3 py-2 text-[13px] text-[#1c1714] outline-none focus:border-[#ff5a1f]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
                  Password
                </label>
                <input
                  type="password"
                  required
                  minLength={tab === "signup" ? 8 : 1}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-3 py-2 text-[13px] text-[#1c1714] outline-none focus:border-[#ff5a1f]"
                />
              </div>
              {tab === "signup" && (
                <div className="pt-2">
                  <ProfileFields
                    showName
                    address={address}
                    setAddress={setAddress}
                    name={name}
                    setName={setName}
                    city={city}
                    setCity={setCity}
                    diet={diet}
                    setDiet={setDiet}
                    allergens={allergens}
                    toggleAllergen={toggleAllergen}
                    budget={budget}
                    setBudget={setBudget}
                  />
                </div>
              )}
              <button
                type="submit"
                disabled={loading}
                className="mt-2 w-full rounded-xl bg-[#ff5a1f] py-2 text-[12.5px] font-semibold text-white transition-colors hover:bg-[#EA580C] disabled:opacity-50"
              >
                {loading
                  ? "Authenticating..."
                  : tab === "login"
                    ? "Sign In"
                    : "Create Account"}
              </button>
            </form>
          )}
        </div>
      </div>
    </dialog>
  );
}

interface ProfileFieldsProps {
  address?: string;
  setAddress?: (v: string) => void;
  showName: boolean;
  name: string;
  setName: (v: string) => void;
  city: string;
  setCity: (v: string) => void;
  diet: DietType;
  setDiet: (v: DietType) => void;
  allergens: string[];
  toggleAllergen: (v: string) => void;
  budget: number;
  setBudget: (v: number) => void;
}

function ProfileFields({
  address,
  setAddress,
  showName,
  name,
  setName,
  city,
  setCity,
  diet,
  setDiet,
  allergens,
  toggleAllergen,
  budget,
  setBudget,
}: ProfileFieldsProps) {
  return (
    <div className="space-y-3">
      {showName && (
        <div>
          <label className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
            Name
          </label>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-3 py-1.5 text-[12.5px] text-[#1c1714] outline-none focus:border-[#ff5a1f]"
          />
        </div>
      )}

      {setAddress && (
        <label className="block">
          <span className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
            Delivery address
          </span>
          <input
            type="text"
            autoComplete="street-address"
            maxLength={500}
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            placeholder="Flat, street and area"
            className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-3 py-1.5 text-[12.5px] text-[#1c1714] outline-none focus:border-[#ff5a1f]"
          />
        </label>
      )}
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
            City
          </label>
          <select
            value={city}
            onChange={(e) => setCity(e.target.value)}
            className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-2.5 py-1.5 text-[12.5px] text-[#1c1714] outline-none focus:border-[#ff5a1f]"
          >
            {CITY_OPTIONS.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
            Budget Cap (₹)
          </label>
          <input
            type="number"
            min={showName ? 50 : 1}
            max={100000}
            step={1}
            required
            value={budget || ""}
            onChange={(e) => setBudget(Number(e.target.value))}
            className="w-full rounded-xl border border-[#eae1d5] bg-[#faf6f0] px-2.5 py-1.5 text-[12.5px] text-[#1c1714] outline-none focus:border-[#ff5a1f] tabular-nums"
          />
        </div>
      </div>

      <div>
        <label className="mb-1.5 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
          Diet
        </label>
        <div className="grid grid-cols-4 gap-1.5">
          {(["jain", "veg", "eggetarian", "nonveg"] as DietType[]).map((d) => {
            const active = diet === d;
            return (
              <button
                key={d}
                type="button"
                onClick={() => setDiet(d)}
                className={`rounded border px-2 py-1.5 text-[10.5px] transition-colors ${
                  active
                    ? DIET_META[d].badge
                    : "border-[#eae1d5] bg-[#faf6f0] text-[#6B5E54] hover:border-[#2E323E]"
                }`}
              >
                {DIET_META[d].shortLabel}
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <label className="mb-1.5 block text-[10px] uppercase tracking-wider text-[#6B5E54]">
          Allergies
        </label>
        <div className="flex flex-wrap gap-1.5">
          {ALLERGEN_OPTIONS.map((alg) => {
            const active = allergens.includes(alg);
            return (
              <button
                key={alg}
                type="button"
                onClick={() => toggleAllergen(alg)}
                className={`rounded border px-2 py-1 text-[10.5px] transition-colors ${
                  active
                    ? "border-[#EF4444]/45 bg-[#EF4444]/12 text-[#b21643]"
                    : "border-[#eae1d5] bg-[#faf6f0] text-[#6B5E54] hover:border-[#2E323E]"
                }`}
              >
                {alg.replace("_", " ")}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
