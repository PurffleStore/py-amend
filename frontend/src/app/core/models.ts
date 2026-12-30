export type Box = [number, number, number, number];
export type Size = [number, number];

/** Steps of the running training; total is 0 when none runs. */
export interface TrainingProgress { model: string | null; done: number; total: number; step: string }
/** How a training ended. `unknown`: the server was started again meanwhile, or never got it. */
export interface TrainingOutcome { state: 'running' | 'done' | 'failed' | 'unknown'; model: string | null; status: number | null; message: string | null }
export interface AppInfo { company_name: string }

export interface ModelInfo { id: string; name: string; created: string; pairs: [string, string][]; instructions?: string }

/** One difference between an original PDF and its processed version. */
export interface Change {
  id: number;
  title: string;
  what: string;
  kind: string;
  action: string;
  before: string;
  after: string;
  is_color: boolean;
  page: number | null;
  processed_page: number | null;
  before_box: Box | null;
  after_box: Box | null;
  status: 'learned' | 'not_learned' | 'consequence';
  reason: string;
  group: number | null;
  reproduced: boolean | null;
}

export interface Score { reproduced: number; total: number }

export interface ExamplePair {
  names: [string, string];
  changes: Change[];
  proof: Score & { notes: string[] };
  held_out?: Score;
  pages: [number, number];
  sizes: [Size[], Size[]];
  notes: string[];
}

export interface Rule {
  id: string;
  type: string;
  where: string;
  what: string;
  confidence: number;
  enabled: boolean;
  warning: string | null;
  note: string | null;
  seen: number;
  documents: number;
  alternatives: { what: string }[] | null;
  /** [example, change] numbers this pattern was learned from. */
  evidence: [number, number][];
}

export interface ModelDetail { info: ModelInfo; rules: Rule[]; pairs: ExamplePair[]; outdated: boolean }

export interface DocumentInfo { id: string; name: string; created: string; version: number; model?: string;
  /** Enlarged pages the last change also updated. */
  updated?: number[] }

export interface PropertyField {
  name: string;
  label: string;
  type: string;
  value: string | number | boolean | null;
  choices: string[] | null;
}

export interface PdfElement { id: number; kind: string; page: number; box: Box; label: string; fields: PropertyField[] }
/** Page `page` shows `area` of page `source` enlarged. `button`: the element whose place decides on the area, if there is one. */
export interface Zoom { page: number; source: number; area: Box; button: number | null;
  /** Its content was put in another order by hand, so it is not cropped again when the button moves. */
  is_arranged?: boolean;
  /** Everything on ordinary pages that opens this page. */
  openers?: number[] }
/** A button of which it is not certain that its page shows what it covers. */
export interface UnclearLink { button: number; target: number }
export interface PdfDocument { info: DocumentInfo; sizes: Size[]; elements: PdfElement[]; notes: string[]; zooms?: Zoom[]; unclear?: UnclearLink[] }

/** One change a model makes to a new PDF. */
export interface Step { element: string; role: string; page: number; box: Box | null; property: string; is_color: boolean; before: string; after: string }
/** Wording the example wrote for one document, which a new PDF needs its own version of. */
export interface Question { key: string; caption: string; example: string }
/** A place the model thinks may be meant. It is left alone unless the user accepts it. */
export interface Unsure { key: string; page: number; box: Box; element: string; what: string; probability: number }
export type PlanId = 'free' | 'pro' | 'premium';
/** What a company can subscribe to; null means without a limit. */
export interface PricePlan {
  id: PlanId; name: string; price: number; for: string; models: number | null; samples: number | null; pdfs: number | null; pages: number | null; people: number | null; ai_chat: boolean;
}
export type SubscriptionStatus = 'active' | 'cancelled' | 'past_due' | 'ended' | 'revoked' | 'invalid';
export interface Billing {
  /** The developer's account: no limits, no plan and nothing to pay. */
  is_unlimited: boolean;
  is_set_up: boolean; is_enforced: boolean; plan: PlanId | null; plans: PricePlan[]; used: { models: number; pdfs: number; people: number }; manage_url: string; checkout: Partial<Record<PlanId, string>>;
  subscription: { plan: PlanId; status: SubscriptionStatus; email: string; recurrence: string; purchased: string; checked: string; problem: string; is_paying: boolean; is_test: boolean; key: string } | null;
}

/** What a model would do to a PDF. */
export interface Plan { steps: Step[]; notes: string[]; questions: Question[]; unsure: Unsure[]; instructions?: Wishes | null }
export interface Applied { info: DocumentInfo; steps: Step[]; notes: string[]; original_pages: number; instructions?: Wishes | null }

/** What the program read from the instructions and the reference PDF for one PDF. */
export interface Wishes { understood: string[]; ignored: { text: string; why: string }[]; has_effect: boolean }

/** The answer to a chat message about a PDF. `element` is where the changed element is now. */
export interface ChatReply { message: string; applied: boolean; page: number; element: { kind: string; page: number; box: Box } | null; notes: string[] }

/** What the program will do with training instructions, and the sentences it cannot use. */
export interface InstructionsRead { understood: string[]; ignored: string[]; hint: string }

/** 'admin' runs a company; 'developer' runs the application itself, has no plan limits and never pays. */
export type UserRole = 'admin' | 'user' | 'developer';
export interface ModelOption { id: string; name: string }

export interface Session {
  user: { id: string; full_name: string; email: string; role: UserRole };
  organisation: { id: string; name: string };
  /** The model a user works with until signing out; administrators have none. */
  model: ModelOption | null;
}

export interface Person {
  id: string; full_name: string; email: string; role: UserRole; is_active: boolean; is_owner: boolean; last_login: string | null;
  model_ids: string[];
}
export interface NewPerson { full_name: string; email: string; password: string; role: Exclude<UserRole, 'developer'> }

export type CorrectionStatus = 'submitted' | 'approved' | 'rejected' | 'trained';
export type CorrectionSide = 'original' | 'generated' | 'corrected';

/** A PDF a user corrected and sent to the administrators as an extra training sample. */
export interface Correction {
  id: string; document_id: string; model_id: string; model_name: string; name: string; author: string; note: string; edits: number;
  status: CorrectionStatus; reviewer: string; review_note: string; created: string; reviewed: string | null;
}
export interface CorrectionDetail extends Correction { sizes: Record<CorrectionSide, Size[]> }

export interface Notice { id: number; kind: string; title: string; body: string; entity_id: string | null; is_read: boolean; created: string }
export interface NoticeList { items: Notice[]; unread: number }

export interface SignUpDetails { company_name: string; full_name: string; email: string; password: string }
