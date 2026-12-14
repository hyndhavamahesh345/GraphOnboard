const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

// Types
export interface Repository {
  id: string;
  github_url: string;
  github_owner: string;
  github_name: string;
  status: 'pending' | 'cloning' | 'parsing' | 'embedding' | 'completed' | 'partial' | 'failed';
  description?: string;
  primary_language?: string;
  languages: string[];
  total_files: number;
  total_chunks: number;
  last_indexed_at?: string;
  created_at: string;
}

export interface ChatSession {
  id: string;
  repo_id: string;
  title?: string;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  retrieved_chunks?: Array<{ id: string; file: string }>;
  retrieval_meta?: Record<string, unknown>;
  created_at: string;
}

export interface StreamingChunk {
  type: 'content' | 'sources' | 'meta' | 'done' | 'error';
  content?: string;
  sources?: Array<{
    file: string;
    content: string;
    start_line: number;
    end_line: number;
    score: number;
  }>;
  meta?: {
    intent?: string;
    profile?: string;
    grounding?: string;
    graph_available?: boolean;
    latency_ms?: {
      retrieval?: number;
      rerank?: number;
      graph?: number;
    };
    debug?: Record<string, unknown>;
  };
  error?: string;
}

export interface SearchResult {
  chunk_id: string;
  file_path: string;
  content: string;
  chunk_type: string;
  score: number;
  start_line: number;
  end_line: number;
}

// Learning Types
export interface Persona {
  id: string;
  name: string;
  description: string;
  icon: string;
}

export interface Lesson {
  id: string;
  title: string;
  description: string;
  type: 'concept' | 'code_tour' | 'quiz';
  estimated_minutes: number;
}

export interface Module {
  title: string;
  description: string;
  lessons: Lesson[];
}

export interface Syllabus {
  repo_id: string;
  persona: string;
  title: string;
  description: string;
  modules: Module[];
  quality_meta?: Record<string, unknown> | null;
  cache_info?: CacheInfo | null;
}

export interface CodeReference {
  file_path: string;
  start_line: number;
  end_line: number;
  content?: string;
  description: string;
}

export interface LessonContent {
  id: string;
  title: string;
  content_markdown: string;
  code_references: CodeReference[];
  diagram_mermaid?: string;
  persona?: string | null;
  module_id?: string | null;
  quality_meta?: Record<string, unknown> | null;
  cache_info?: CacheInfo | null;
}

export interface CacheInfo {
  source: string;
  generated_at?: string | null;
  expires_at?: string | null;
  prompt_version?: string | null;
  cache_hit?: boolean;
}

export interface CodeTour {
  title: string;
  steps: Array<{
    file: string;
    line: number;
    description: string;
    title?: string;
  }>;
}

// API Client
// Quiz Types
export interface Question {
  id: string;
  text: string;
  options: string[];
  correct_option_index: number;
  explanation: string;
}

export interface Quiz {
  lesson_id: string;
  questions: Question[];
}

// Gamification Types
export interface LevelInfo {
  level: number;
  title: string;
  icon: string;
  current_xp: number;
  xp_for_next_level: number;
  xp_progress: number;
}

export interface StreakInfo {
  current: number;
  longest: number;
  active_today: boolean;
}

export interface UserStats {
  total_xp: number;
  level: LevelInfo;
  streak: StreakInfo;
  lessons_completed: number;
  quizzes_passed: number;
  challenges_completed: number;
  perfect_quizzes: number;
}

export interface Achievement {
  key: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  xp_reward: number;
  requirement?: number;
  unlocked: boolean;
}

export interface XPGain {
  amount: number;
  reason: string;
  bonus?: number;
  bonus_reason?: string;
}

export interface LessonCompleteResponse {
  xp_gained: XPGain;
  stats: UserStats;
}

export interface QuizResultResponse {
  xp_gained: XPGain;
  stats: UserStats;
  is_pass: boolean;
  is_perfect: boolean;
}

// Challenge Types
export type ChallengeType = 'bug_hunt' | 'code_trace' | 'fill_blank';

export interface BugHuntChallengeData {
  description: string;
  code_snippet: string;
  bug_line: number;
  bug_description: string;
  hint: string;
}

export interface CodeTraceChallengeData {
  description: string;
  code_snippet: string;
  question: string;
  options: string[];
  correct_index: number;
  explanation: string;
}

export interface FillBlankChallengeData {
  description: string;
  code_with_blanks: string;
  blanks: Array<{ id: string; answer: string; options: string[] }>;
}

export type ChallengeData = BugHuntChallengeData | CodeTraceChallengeData | FillBlankChallengeData;

export interface Challenge<TData extends ChallengeData = ChallengeData> {
  id: string;
  lesson_id: string;
  challenge_type: ChallengeType;
  data: TData;
  completed: boolean;
  used_hint: boolean;
}

export interface FillBlankValidationItem {
  id: string;
  correct: boolean;
  correct_answer: string;
  user_answer: string;
}

export interface ChallengeResult {
  correct: boolean;
  explanation?: string;
  correct_answer?: string;
  correct_line?: number;
  correct_index?: number;
  results?: FillBlankValidationItem[];
  xp_earned?: number;
  xp_gained?: XPGain;
  stats?: UserStats;
}

export interface PlatformConfig {
  demo_mode: boolean;
  demo_repo_id?: string | null;
  demo_repo_full_name: string;
  demo_repo_url: string;
  demo_banner_text: string;
  allow_public_imports: boolean;
  busy_mode: boolean;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  retryAfterSeconds?: number;

  constructor(message: string, status: number, code?: string, retryAfterSeconds?: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export interface AuthUser {
  id: string;
  email: string;
  name?: string | null;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

class ApiClient {
  private baseUrl: string;
  // Short-lived access token kept strictly in memory (never in localStorage).
  private accessToken: string | null = null;
  private refreshPromise: Promise<boolean> | null = null;

  constructor() {
    this.baseUrl = API_URL;
  }

  getAccessToken(): string | null {
    return this.accessToken;
  }

  clearAccessToken(): void {
    this.accessToken = null;
  }

  private async request(input: string, init: RequestInit = {}, allowRefresh = true): Promise<Response> {
    const headers = new Headers(init.headers);
    if (this.accessToken && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${this.accessToken}`);
    }

    const res = await globalThis.fetch(input, {
      ...init,
      headers,
      credentials: 'include',
    });

    if (res.status === 401 && allowRefresh) {
      const refreshed = await this.refreshSession();
      if (refreshed && this.accessToken) {
        const retryHeaders = new Headers(init.headers);
        retryHeaders.set('Authorization', `Bearer ${this.accessToken}`);
        return globalThis.fetch(input, {
          ...init,
          headers: retryHeaders,
          credentials: 'include',
        });
      }
    }

    return res;
  }

  async login(email: string, password: string): Promise<AuthTokenResponse> {
    const res = await globalThis.fetch(`${this.baseUrl}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ email, password }),
    });
    await this.ensureOk(res, 'Failed to sign in');
    const data: AuthTokenResponse = await res.json();
    this.accessToken = data.access_token;
    return data;
  }

  async register(email: string, password: string, name?: string): Promise<AuthTokenResponse> {
    const res = await globalThis.fetch(`${this.baseUrl}/api/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ email, password, name }),
    });
    await this.ensureOk(res, 'Failed to create account');
    const data: AuthTokenResponse = await res.json();
    this.accessToken = data.access_token;
    return data;
  }

  async refreshSession(): Promise<boolean> {
    if (this.refreshPromise) {
      return this.refreshPromise;
    }
    this.refreshPromise = (async () => {
      try {
        const res = await globalThis.fetch(`${this.baseUrl}/api/auth/refresh`, {
          method: 'POST',
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'include',
        });
        if (!res.ok) {
          this.accessToken = null;
          return false;
        }
        const data: AuthTokenResponse = await res.json();
        this.accessToken = data.access_token;
        return true;
      } catch {
        this.accessToken = null;
        return false;
      } finally {
        this.refreshPromise = null;
      }
    })();
    return this.refreshPromise;
  }

  async logout(): Promise<void> {
    try {
      await globalThis.fetch(`${this.baseUrl}/api/auth/logout`, {
        method: 'POST',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'include',
      });
    } finally {
      this.accessToken = null;
    }
  }

  async getCurrentUser(): Promise<AuthUser> {
    const res = await this.request(`${this.baseUrl}/api/auth/me`);
    await this.ensureOk(res, 'Not authenticated');
    return res.json();
  }

  private async toApiError(res: Response, fallbackMessage: string): Promise<ApiError> {
    const retryAfterHeader = res.headers.get('Retry-After');
    const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : undefined;

    // Read the body exactly once. res.json() consumes the stream even when parsing
    // fails, so a subsequent res.text() throws "body stream already read" -- which is
    // why every non-JSON error body (an nginx 502 page, a plain-text 500) used to be
    // silently replaced by the generic fallback.
    let raw = '';
    try {
      raw = await res.text();
    } catch {
      return new ApiError(fallbackMessage, res.status, undefined, retryAfter);
    }

    let payload: unknown;
    try {
      payload = JSON.parse(raw);
    } catch {
      // Not JSON: surface the body itself, which is more useful than a generic string.
      return new ApiError(raw.trim() || fallbackMessage, res.status, undefined, retryAfter);
    }

    const detail = (payload as { detail?: unknown } | null)?.detail;

    if (typeof detail === 'string') {
      return new ApiError(detail, res.status, undefined, retryAfter);
    }

    // FastAPI validation errors send `detail` as an *array* of {loc, msg, type}.
    // typeof [] === 'object', so the object branch below used to swallow these and
    // read .message off an array -- turning every 422 into the generic fallback.
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => {
          const entry = item as { loc?: unknown[]; msg?: string } | null;
          if (!entry?.msg) return null;
          const field = Array.isArray(entry.loc)
            ? entry.loc.filter((p) => p !== 'body').join('.')
            : '';
          return field ? `${field}: ${entry.msg}` : entry.msg;
        })
        .filter((m): m is string => Boolean(m));
      return new ApiError(messages.join('; ') || fallbackMessage, res.status, 'VALIDATION_ERROR', retryAfter);
    }

    if (detail && typeof detail === 'object') {
      const obj = detail as { message?: string; code?: string; retry_after_seconds?: number };
      return new ApiError(
        obj.message || fallbackMessage,
        res.status,
        obj.code,
        obj.retry_after_seconds ?? retryAfter,
      );
    }

    return new ApiError(fallbackMessage, res.status, undefined, retryAfter);
  }

  private async ensureOk(res: Response, fallbackMessage: string): Promise<void> {
    if (!res.ok) {
      throw await this.toApiError(res, fallbackMessage);
    }
  }

  // Repository endpoints
  async createRepo(githubUrl: string, branch?: string): Promise<Repository> {
    const res = await this.request(`${this.baseUrl}/api/repos/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ github_url: githubUrl, branch }),
    });
    await this.ensureOk(res, 'Failed to import repository');
    return res.json();
  }

  async listRepos(): Promise<{ repositories: Repository[]; total: number }> {
    const res = await this.request(`${this.baseUrl}/api/repos/`);
    await this.ensureOk(res, 'Failed to fetch repositories');
    return res.json();
  }

  async getRepo(repoId: string): Promise<Repository> {
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}`);
    await this.ensureOk(res, 'Failed to fetch repository');
    return res.json();
  }

  async getRepoFileContent(repoId: string, path: string): Promise<{ content: string }> {
    // Sanitize path: remove leading @/ or similar aliases that LLMs might hallucinate
    const sanitizedPath = path.replace(/^@\//, 'src/').replace(/^~\//, '');
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/files/content?path=${encodeURIComponent(sanitizedPath)}`);
    await this.ensureOk(res, 'Failed to fetch file content');
    return res.json();
  }

  async deleteRepo(repoId: string): Promise<void> {
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}`, {
      method: 'DELETE',
    });
    await this.ensureOk(res, 'Failed to delete repository');
  }

  async seedDemo(): Promise<{ status: string; repo_id: string; message: string }> {
    const res = await this.request(`${this.baseUrl}/api/repos/demo/seed`, {
      method: 'POST',
    });
    await this.ensureOk(res, 'Failed to seed demo repository');
    return res.json();
  }

  async getPlatformConfig(): Promise<PlatformConfig> {
    const res = await this.request(`${this.baseUrl}/api/platform/config`);
    await this.ensureOk(res, 'Failed to load platform configuration');
    return res.json();
  }

  // Chat endpoints
  async createSession(repoId: string): Promise<{ id: string }> {
    const res = await this.request(`${this.baseUrl}/api/chat/sessions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repo_id: repoId }),
    });
    await this.ensureOk(res, 'Failed to create chat session');
    return res.json();
  }

  async getSession(sessionId: string): Promise<ChatSession> {
    const res = await this.request(`${this.baseUrl}/api/chat/sessions/${sessionId}`);
    await this.ensureOk(res, 'Failed to fetch chat session');
    return res.json();
  }

  async *streamChat(sessionId: string, content: string): AsyncGenerator<StreamingChunk> {
    const res = await this.request(`${this.baseUrl}/api/chat/sessions/${sessionId}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    });

    await this.ensureOk(res, 'Failed to send chat message');

    const reader = res.body?.getReader();
    const decoder = new TextDecoder();

    if (!reader) {
      throw new Error('No response body');
    }

    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.slice(6));
            yield data as StreamingChunk;
          } catch {
            // Skip invalid JSON
          }
        }
      }
    }
  }

  // Search endpoint
  async search(repoId: string, query: string, limit = 10): Promise<{ results: SearchResult[] }> {
    const res = await this.request(`${this.baseUrl}/api/search/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repo_id: repoId, query, limit }),
    });
    await this.ensureOk(res, 'Search request failed');
    return res.json();
  }

  // Learning endpoints
  async getPersonas(): Promise<Persona[]> {
    const res = await this.request(`${this.baseUrl}/api/learning/personas`);
    await this.ensureOk(res, 'Failed to fetch personas');
    return res.json();
  }

  async generateSyllabus(
    repoId: string,
    persona: string,
    options?: { forceRegenerate?: boolean; includeQualityMeta?: boolean }
  ): Promise<Syllabus> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/curriculum`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        persona,
        force_regenerate: options?.forceRegenerate ?? false,
        include_quality_meta: options?.includeQualityMeta ?? false,
      }),
    });
    await this.ensureOk(res, 'Failed to generate syllabus');
    return res.json();
  }

  async getSyllabus(
    repoId: string,
    persona: string,
    options?: { refresh?: boolean; includeQualityMeta?: boolean }
  ): Promise<Syllabus> {
    const query = new URLSearchParams();
    query.set('persona', persona);
    if (options?.refresh) query.set('refresh', 'true');
    if (options?.includeQualityMeta) query.set('include_quality_meta', 'true');
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/curriculum?${query.toString()}`);
    await this.ensureOk(res, 'Failed to fetch syllabus');
    return res.json();
  }

  async generateLesson(
    repoId: string,
    lessonId: string,
    title: string,
    options?: { persona?: string; moduleId?: string; forceRegenerate?: boolean }
  ): Promise<LessonContent> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title,
        persona: options?.persona,
        module_id: options?.moduleId,
        force_regenerate: options?.forceRegenerate ?? false,
      }),
    });
    await this.ensureOk(res, 'Failed to generate lesson content');
    return res.json();
  }

  async getLesson(
    repoId: string,
    lessonId: string,
    persona: string,
    options?: { refresh?: boolean; moduleId?: string }
  ): Promise<LessonContent> {
    const query = new URLSearchParams();
    query.set('persona', persona);
    if (options?.refresh) query.set('refresh', 'true');
    if (options?.moduleId) query.set('module_id', options.moduleId);
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}?${query.toString()}`);
    await this.ensureOk(res, 'Failed to fetch lesson content');
    return res.json();
  }

  async generateQuiz(repoId: string, lessonId: string, contextContent: string): Promise<Quiz> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}/quiz`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ context_content: contextContent }),
    });
    await this.ensureOk(res, 'Failed to generate quiz');
    return res.json();
  }

  async getDependencyGraph(
    repoId: string,
    params?: {
      granularity?: 'auto' | 'module' | 'file';
      scope?: string;
      focusNode?: string;
      hops?: number;
    }
  ): Promise<DependencyGraph> {
    const query = new URLSearchParams();
    if (params?.granularity) query.set('granularity', params.granularity);
    if (params?.scope) query.set('scope', params.scope);
    if (params?.focusNode) query.set('focus_node', params.focusNode);
    if (typeof params?.hops === 'number') query.set('hops', String(params.hops));
    const qs = query.toString();
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/graph${qs ? `?${qs}` : ''}`);
    await this.ensureOk(res, 'Failed to generate graph');
    return res.json();
  }

  // Gamification endpoints
  async getUserStats(repoId: string): Promise<UserStats> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/stats`);
    await this.ensureOk(res, 'Failed to fetch user stats');
    return res.json();
  }

  async getAchievements(repoId: string): Promise<Achievement[]> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/achievements`);
    await this.ensureOk(res, 'Failed to fetch achievements');
    return res.json();
  }

  async getCompletedLessons(repoId: string, persona?: string): Promise<string[]> {
    const query = new URLSearchParams();
    if (persona) query.set('persona', persona);
    const suffix = query.toString();
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/progress${suffix ? `?${suffix}` : ''}`);
    await this.ensureOk(res, 'Failed to fetch lesson progress');
    const data = await res.json();
    return data.completed_lessons || [];
  }

  async completeLesson(
    repoId: string,
    lessonId: string,
    timeSpentSeconds: number,
    options?: { persona?: string; moduleId?: string }
  ): Promise<LessonCompleteResponse> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        time_spent_seconds: timeSpentSeconds,
        persona: options?.persona,
        module_id: options?.moduleId,
      }),
    });
    await this.ensureOk(res, 'Failed to complete lesson');
    return res.json();
  }

  async submitQuizResult(repoId: string, lessonId: string, score: number): Promise<QuizResultResponse> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}/quiz/result`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ score }),
    });
    await this.ensureOk(res, 'Failed to submit quiz result');
    return res.json();
  }

  async recordGraphView(repoId: string): Promise<{ achievement_unlocked?: Achievement; already_viewed?: boolean }> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/graph/viewed`, {
      method: 'POST',
    });
    await this.ensureOk(res, 'Failed to record graph view');
    return res.json();
  }

  async recordGraphNodeViewed(
    repoId: string,
    nodeId: string
  ): Promise<{
    unique_nodes_viewed: number;
    new_view: boolean;
    achievements_unlocked?: Array<{
      key: string;
      name: string;
      description: string;
      icon: string;
      category: string;
      xp_reward: number;
      requirement?: number;
    }>;
  }> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/graph/nodes/viewed`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ node_id: nodeId }),
    });
    await this.ensureOk(res, 'Failed to record graph node interaction');
    return res.json();
  }

  // Challenge endpoints
  async generateChallenge(repoId: string, lessonId: string, challengeType: ChallengeType, context: string = ''): Promise<Challenge> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}/challenge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ challenge_type: challengeType, context }),
    });
    await this.ensureOk(res, 'Failed to generate challenge');
    return res.json();
  }

  async validateChallenge(
    repoId: string,
    challengeType: ChallengeType,
    challenge: Challenge,
    answer: number | string[],
    usedHint = false
  ): Promise<ChallengeResult> {
    const endpoint = `${this.baseUrl}/api/learning/${repoId}/challenges/validate/${challengeType}`;
    const body = challengeType === 'bug_hunt'
      ? { challenge, selected_line: answer, used_hint: usedHint }
      : challengeType === 'code_trace'
        ? { challenge, selected_index: answer, used_hint: usedHint }
        : { challenge, answers: answer, used_hint: usedHint };

    const res = await this.request(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    await this.ensureOk(res, 'Failed to validate challenge');
    return res.json();
  }

  async exportCodeTour(repoId: string, lessonId: string, options?: { persona?: string }): Promise<CodeTour> {
    const query = new URLSearchParams();
    if (options?.persona) query.set('persona', options.persona);
    const suffix = query.toString();
    const res = await this.request(
      `${this.baseUrl}/api/learning/${repoId}/lessons/${lessonId}/export/codetour${suffix ? `?${suffix}` : ''}`
    );
    await this.ensureOk(res, 'Failed to export CodeTour');
    return res.json();
  }

  async getUserActivity(repoId: string): Promise<Record<string, number>> {
    const res = await this.request(`${this.baseUrl}/api/learning/${repoId}/activity`);
    await this.ensureOk(res, 'Failed to load activity');
    return res.json();
  }

  // Graphify Knowledge Graph APIs
  async getGraphifyStatus(repoId: string): Promise<GraphifyStatusResponse> {
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/graphify/status`);
    await this.ensureOk(res, 'Failed to fetch Graphify status');
    return res.json();
  }

  async getGraphifyGraph(
    repoId: string,
    options?: {
      commitSha?: string;
      confidence?: GraphifyConfidence;
      communityId?: number;
      search?: string;
      nodeLimit?: number;
      nodeOffset?: number;
      edgeLimit?: number;
      edgeOffset?: number;
    }
  ): Promise<GraphifyGraphResponse> {
    const query = new URLSearchParams();
    if (options?.commitSha) query.set('commit_sha', options.commitSha);
    if (options?.confidence) query.set('confidence', options.confidence);
    if (options?.communityId !== undefined) query.set('community_id', String(options.communityId));
    if (options?.search) query.set('search', options.search);
    if (options?.nodeLimit !== undefined) query.set('node_limit', String(options.nodeLimit));
    if (options?.nodeOffset !== undefined) query.set('node_offset', String(options.nodeOffset));
    if (options?.edgeLimit !== undefined) query.set('edge_limit', String(options.edgeLimit));
    if (options?.edgeOffset !== undefined) query.set('edge_offset', String(options.edgeOffset));
    const suffix = query.toString();
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/graphify${suffix ? `?${suffix}` : ''}`);
    await this.ensureOk(res, 'Failed to load Graphify graph');
    return res.json();
  }

  async getGraphifyCommunities(repoId: string, commitSha?: string): Promise<GraphifyCommunitiesResponse> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/graphify/communities${suffix}`);
    await this.ensureOk(res, 'Failed to load Graphify communities');
    return res.json();
  }

  async getGraphifyGodNodes(repoId: string, commitSha?: string): Promise<GraphifyGodNodesResponse> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/graphify/god-nodes${suffix}`);
    await this.ensureOk(res, 'Failed to load Graphify god nodes');
    return res.json();
  }

  // Phase 3 Onboarding APIs
  async generateOnboardingPath(
    repoId: string,
    options?: { commitSha?: string; forceRegenerate?: boolean }
  ): Promise<OnboardingPathResponse> {
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/onboarding/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        commit_sha: options?.commitSha,
        force_regenerate: options?.forceRegenerate ?? false,
      }),
    });
    await this.ensureOk(res, 'Failed to generate onboarding path');
    return res.json();
  }

  async getOnboardingOverview(repoId: string, commitSha?: string): Promise<OnboardingOverview> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/onboarding/overview${suffix}`);
    await this.ensureOk(res, 'Failed to load repository overview');
    return res.json();
  }

  async getOnboardingModules(repoId: string, commitSha?: string): Promise<OnboardingModule[]> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/onboarding/modules${suffix}`);
    await this.ensureOk(res, 'Failed to load onboarding modules');
    return res.json();
  }

  async getOnboardingLesson(
    repoId: string,
    moduleId: string,
    commitSha?: string
  ): Promise<OnboardingLessonResponse> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(
      `${this.baseUrl}/api/repos/${repoId}/onboarding/modules/${encodeURIComponent(moduleId)}${suffix}`
    );
    await this.ensureOk(res, 'Failed to load onboarding lesson');
    return res.json();
  }

  async askOnboardingQuestion(
    repoId: string,
    question: string,
    options?: { moduleId?: string; commitSha?: string }
  ): Promise<OnboardingAskResponse> {
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/onboarding/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question,
        module_id: options?.moduleId,
        commit_sha: options?.commitSha,
      }),
    });
    await this.ensureOk(res, 'Failed to answer onboarding question');
    return res.json();
  }

  async getOnboardingQuiz(
    repoId: string,
    moduleId: string,
    commitSha?: string
  ): Promise<OnboardingQuizResponse> {
    const suffix = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : '';
    const res = await this.request(
      `${this.baseUrl}/api/repos/${repoId}/onboarding/modules/${encodeURIComponent(moduleId)}/quiz${suffix}`
    );
    await this.ensureOk(res, 'Failed to load onboarding quiz');
    return res.json();
  }

  async submitOnboardingQuiz(
    repoId: string,
    moduleId: string,
    answers: number[],
    options?: { commitSha?: string; userId?: string }
  ): Promise<OnboardingQuizSubmitResponse> {
    const res = await this.request(
      `${this.baseUrl}/api/repos/${repoId}/onboarding/modules/${encodeURIComponent(moduleId)}/quiz/submit`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          answers,
          commit_sha: options?.commitSha,
          user_id: options?.userId ?? 'default',
        }),
      }
    );
    await this.ensureOk(res, 'Failed to submit quiz');
    return res.json();
  }

  async getOnboardingProgress(
    repoId: string,
    options?: { commitSha?: string; userId?: string }
  ): Promise<OnboardingProgressResponse> {
    const query = new URLSearchParams();
    if (options?.commitSha) query.set('commit_sha', options.commitSha);
    if (options?.userId) query.set('user_id', options.userId);
    const suffix = query.toString();
    const res = await this.request(`${this.baseUrl}/api/repos/${repoId}/onboarding/progress${suffix ? `?${suffix}` : ''}`);
    await this.ensureOk(res, 'Failed to load onboarding progress');
    return res.json();
  }

  async completeOnboardingModule(
    repoId: string,
    moduleId: string,
    options?: { commitSha?: string; userId?: string; timeSpentSeconds?: number }
  ): Promise<OnboardingProgressResponse> {
    const res = await this.request(
      `${this.baseUrl}/api/repos/${repoId}/onboarding/modules/${encodeURIComponent(moduleId)}/complete`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          commit_sha: options?.commitSha,
          user_id: options?.userId ?? 'default',
          time_spent_seconds: options?.timeSpentSeconds ?? 0,
        }),
      }
    );
    await this.ensureOk(res, 'Failed to complete onboarding module');
    return res.json();
  }

  async completeOnboardingChallenge(
    repoId: string,
    challengeId: string,
    options?: { commitSha?: string; userId?: string; usedHint?: boolean }
  ): Promise<OnboardingProgressResponse> {
    const res = await this.request(
      `${this.baseUrl}/api/repos/${repoId}/onboarding/challenges/${encodeURIComponent(challengeId)}/complete`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          commit_sha: options?.commitSha,
          user_id: options?.userId ?? 'default',
          used_hint: options?.usedHint ?? false,
        }),
      }
    );
    await this.ensureOk(res, 'Failed to complete onboarding challenge');
    return res.json();
  }
}

// Graph Types
export interface GraphNode {
  id: string;
  label: string;
  type: string;
  description: string;
  entity?: 'file' | 'module';
  group?: string;
  importance?: number;
  loc?: number;
  exports?: string[];
  module_key?: string;
  member_count?: number;
  loc_total?: number;
  dominant_types?: string[];
  top_files?: string[];
  internal_edge_count?: number;
  external_edge_count?: number;
  internal_density?: number;
  metrics?: {
    in_degree: number;
    out_degree: number;
    degree: number;
    centrality: number;
  };
}

export interface GraphEdge {
  source: string;
  target: string;
  label: string;
  type?: string;
  relation?: string;
  weight?: number;
  confidence?: number;
  rank?: number;
  aggregated_count?: number;
}

export interface DependencyGraphMeta {
  generated_at: string;
  source: 'deterministic' | 'hybrid';
  truncated: boolean;
  view?: 'file' | 'module';
  scope?: string;
  recommended_entry?: 'file' | 'module';
  entry_reason?: string;
  cross_module_ratio?: number;
  internal_edges_summarized?: number;
  raw_stats?: {
    nodes: number;
    edges: number;
    clusters: number;
    density: number;
  };
  edge_budget?: {
    per_node?: number;
    max_edges?: number;
    hops?: number;
    focus?: boolean;
  };
  stats: {
    nodes: number;
    edges: number;
    clusters: number;
    density: number;
  };
}

export interface DependencyGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta?: DependencyGraphMeta;
}

// Graphify Types
export type GraphifyConfidence = 'EXTRACTED' | 'INFERRED' | 'AMBIGUOUS';

export interface GraphifySnapshotSummary {
  snapshot_id: string;
  repository_id: string;
  commit_sha: string;
  status: string;
  graphify_version?: string | null;
  schema_version?: number | null;
  directed: boolean;
  node_count: number;
  edge_count: number;
  extracted_edge_count: number;
  inferred_edge_count: number;
  community_count: number;
  god_node_count: number;
  error_message?: string | null;
  created_at?: string | null;
}

export interface GraphifyStatusResponse {
  repository_id: string;
  graphify_enabled: boolean;
  has_snapshot: boolean;
  latest?: GraphifySnapshotSummary | null;
  snapshots: GraphifySnapshotSummary[];
}

export interface GraphifyNodeItem {
  node_id: string;
  label: string;
  norm_label?: string | null;
  file_type?: string | null;
  node_type?: string | null;
  source_file?: string | null;
  source_location?: string | null;
  community_id?: number | null;
  is_callable: boolean;
  is_external: boolean;
  is_god_node: boolean;
  degree: number;
  origin?: string | null;
}

export interface GraphifyEdgeItem {
  source: string;
  target: string;
  relation: string;
  confidence: GraphifyConfidence;
  confidence_score: number;
  weight: number;
  context?: string | null;
  source_file?: string | null;
  source_location?: string | null;
  origin?: string | null;
}

export interface GraphifyCommunityItem {
  community_id: string;
  cohesion: number;
  node_count: number;
  node_ids: string[];
}

export interface GraphifyCommunitiesResponse {
  repository_id: string;
  commit_sha: string;
  total: number;
  communities: GraphifyCommunityItem[];
}

export interface GraphifyGodNodeItem {
  id: string;
  label: string;
  degree: number;
  source_file?: string | null;
  source_location?: string | null;
  community_id?: number | null;
}

export interface GraphifyGodNodesResponse {
  repository_id: string;
  commit_sha: string;
  total: number;
  god_nodes: GraphifyGodNodeItem[];
}

export interface GraphifyGraphResponse {
  meta: GraphifySnapshotSummary;
  nodes: GraphifyNodeItem[];
  edges: GraphifyEdgeItem[];
  communities: Record<string, { cohesion: number; node_count: number; node_ids: string[] }>;
  god_nodes: Array<{ id: string; label: string; degree: number }>;
  surprises: Array<Record<string, unknown>>;
  pagination: {
    node_limit: number;
    node_offset: number;
    edge_limit: number;
    edge_offset: number;
    filtered_node_count?: number;
  };
}

// Phase 3 Onboarding Types
export interface OnboardingEvidence {
  file_path: string;
  symbol?: string | null;
  source_location?: string | null;
  relation?: string | null;
  confidence?: string | null;
}

export interface OnboardingOverview {
  summary: string;
  technologies: string[];
  architectural_components: Array<{
    community_id: string;
    cohesion: number;
    node_count: number;
    files: string[];
    symbols: string[];
  }>;
  entry_points: string[];
  important_files: string[];
  reading_order: string[];
  evidence: OnboardingEvidence[];
}

export interface OnboardingModule {
  id: string;
  order: number;
  title: string;
  learning_objectives: string[];
  explanation: string;
  relevant_files: string[];
  symbols: string[];
  graph_relationships: Array<{
    source: string;
    target: string;
    relation: string;
    confidence: string;
    source_file?: string | null;
    source_location?: string | null;
  }>;
  practical_exercises: string[];
  estimated_minutes: number;
}

export interface OnboardingPathResponse {
  id: string;
  repository_id: string;
  commit_sha: string;
  graph_backed: boolean;
  overview: OnboardingOverview;
  modules: OnboardingModule[];
  created_at?: string | null;
}

export interface OnboardingLessonResponse {
  module_id: string;
  title: string;
  commit_sha: string;
  content_markdown: string;
  code_references: Array<{
    file_path: string;
    start_line: number;
    end_line: number;
    symbol?: string | null;
    description: string;
  }>;
  graph_relationships: OnboardingModule['graph_relationships'];
  practical_exercises: string[];
  estimated_minutes: number;
}

export interface OnboardingAskResponse {
  question: string;
  answer: string;
  intent: string;
  commit_sha?: string | null;
  sources: Array<{
    file: string;
    start_line: number;
    end_line: number;
    score: number;
  }>;
  graph_context: {
    available?: boolean;
    nodes?: number;
    edges?: number;
    extracted_edges?: number;
    inferred_edges?: number;
  };
}

export interface OnboardingQuizQuestion {
  id: string;
  category: string;
  question: string;
  options: string[];
  related_files: string[];
  correct_option_index?: number | null;
  explanation?: string | null;
}

export interface OnboardingQuizResponse {
  repository_id: string;
  commit_sha: string;
  module_id: string;
  questions: OnboardingQuizQuestion[];
  modification_challenge?: {
    id: string;
    title: string;
    target_file?: string | null;
    prompt: string;
  } | null;
}

export interface OnboardingQuizSubmitResponse {
  module_id: string;
  commit_sha: string;
  score: number;
  correct_count: number;
  total_questions: number;
  feedback: Array<{
    question_id: string;
    chosen_index: number;
    correct_option_index: number;
    is_correct: boolean;
    explanation?: string | null;
  }>;
}

export interface OnboardingProgressResponse {
  repository_id: string;
  commit_sha: string;
  user_id: string;
  completed_modules: string[];
  quiz_scores: Record<string, { score: number; correct: number; total: number }>;
  completed_challenges: string[];
}

export const api = new ApiClient();
