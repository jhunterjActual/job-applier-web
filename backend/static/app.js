// API base url (empty since frontend is served from same origin)
const API_URL = "";
const i18n = window.CareerTrellisI18n;

function t(key, replacements = {}) {
    return i18n.t(key, replacements);
}

// State variables
let currentTab = "dashboard";
let selectedMaterialsJobId = null;
let tailoredResumeSnapshot = "";
let coverLetterSnapshot = "";
let cleanupPreview = null;
let cleanupActionsReady = false;
let cleanupActionEnableTimer = null;
let currentJobs = new Map();
let lifecycleJobId = null;
let lifecycleOpenedFromMaterials = false;
let lifecycleSaveInFlight = false;
let geminiKeyConfigured = false;
let openAIKeyConfigured = false;
let anthropicKeyConfigured = false;
let anthropicAvailable = false;
let googleMapsKeyConfigured = false;
let aiProviderSettingsSaved = false;
let mapsProviderSettingsSaved = false;
let loadedJobs = [];
let jobImportCanonicalUrl = null;
let activeLoadingOperation = null;
let searchStatusPollTimer = null;
let searchStatusPollInFlightGeneration = null;
let searchStatusPollGeneration = 0;
let searchWasObservedActive = false;
let lastAnnouncedSearchPhase = null;
let tailorStatusPollTimer = null;
let tailorStatusPollInFlightGeneration = null;
let tailorStatusPollGeneration = 0;
let lastAnnouncedTailorPhase = null;
let baseResumes = [];
let currentBaseResumeId = null;
let baseResumeSnapshot = null;
let selectedBaseResumeVersion = null;
let applicationInsights = null;
let interviewPrepJobId = null;
let interviewPrepSnapshot = "";
let interviewPrepCompany = "";
let interviewPrepPosition = "";
let engagementJobId = null;
let engagementRecords = [];
let loadedProfile = null;
const modalStack = [];
const modalDismissHandlers = new Map();

// DOM Elements
const navButtons = document.querySelectorAll(".nav-btn");
const tabPanes = document.querySelectorAll(".tab-pane");
const pageTitle = document.getElementById("page-title");
const pageSubtitle = document.getElementById("page-subtitle");
const userDisplayName = document.getElementById("user-display-name");
const apiStatusBadge = document.getElementById("api-status");
const appContainer = document.querySelector(".app-container");
const appAnnouncer = document.getElementById("app-announcer");
const navMenu = document.querySelector(".nav-menu");
const sessionSignout = document.getElementById("session-signout");

// Profile Form Elements
const profileForm = document.getElementById("profile-form");
const providerSecretsForm = document.getElementById("provider-secrets-form");
const pName = document.getElementById("p-name");
const pEmail = document.getElementById("p-email");
const pPhone = document.getElementById("p-phone");
const pGithub = document.getElementById("p-github");
const pLinkedin = document.getElementById("p-linkedin");
const pWebsite = document.getElementById("p-website");
const pInterfaceLanguage = document.getElementById("p-interface-language");
const pAiProvider = document.getElementById("p-ai-provider");
const pAiModel = document.getElementById("p-ai-model");
const pApiKey = document.getElementById("p-apikey");
const pOpenAIApiKey = document.getElementById("p-openai-apikey");
const pAnthropicApiKey = document.getElementById("p-anthropic-apikey");
const pAnthropicKeyStatus = document.getElementById("p-anthropic-key-status");
const pAnthropicKeyHelp = document.getElementById("p-anthropic-key-help");
const anthropicAvailabilityHelp = document.getElementById("anthropic-availability-help");
const pMapsProvider = document.getElementById("p-maps-provider");
const pGoogleApiKey = document.getElementById("p-google-apikey");
const googleMapsKeyGroup = document.getElementById("google-maps-key-group");
const openStreetMapPolicy = document.getElementById("openstreetmap-policy");
const pGeminiKeyStatus = document.getElementById("p-gemini-key-status");
const pGeminiKeyHelp = document.getElementById("p-gemini-key-help");
const pOpenAIKeyStatus = document.getElementById("p-openai-key-status");
const pOpenAIKeyHelp = document.getElementById("p-openai-key-help");
const pGoogleKeyStatus = document.getElementById("p-google-key-status");
const pGoogleKeyHelp = document.getElementById("p-google-key-help");
const pResume = document.getElementById("p-resume");
const pResumeMode = document.getElementById("p-resume-mode");
const pResumeName = document.getElementById("p-resume-name");
const professionalEvidenceEditor = document.getElementById("professional-evidence-editor");
const professionalEvidenceCount = document.getElementById("professional-evidence-count");
const evidenceModeGuidance = document.getElementById("evidence-mode-guidance");
const professionalEvidenceFields = {
    skills: document.getElementById("p-evidence-skills"),
    projects: document.getElementById("p-evidence-projects"),
    portfolio: document.getElementById("p-evidence-portfolio"),
    licenses: document.getElementById("p-evidence-licenses"),
    certifications: document.getElementById("p-evidence-certifications"),
    work_samples: document.getElementById("p-evidence-work-samples")
};
const baseResumeSelect = document.getElementById("base-resume-select");
const newBaseResumeBtn = document.getElementById("new-base-resume-btn");
const duplicateBaseResumeBtn = document.getElementById("duplicate-base-resume-btn");
const baseResumeHistoryBtn = document.getElementById("base-resume-history-btn");
const deleteBaseResumeBtn = document.getElementById("delete-base-resume-btn");
const pPreferUsHeadquarters = document.getElementById("p-prefer-us-headquarters");
const resumeFileUpload = document.getElementById("resume-file-upload");
const resumeOcrConsent = document.getElementById("resume-ocr-consent");
const toggleApiVisibilityBtn = document.getElementById("toggle-api-visibility");
const toggleOpenAIApiVisibilityBtn = document.getElementById("toggle-openai-api-visibility");
const toggleAnthropicApiVisibilityBtn = document.getElementById("toggle-anthropic-api-visibility");
const toggleGoogleApiVisibilityBtn = document.getElementById("toggle-google-api-visibility");
const testAIProviderBtn = document.getElementById("test-ai-provider-btn");
const aiProviderTestStatus = document.getElementById("ai-provider-test-status");
const testMapsProviderBtn = document.getElementById("test-maps-provider-btn");
const mapsProviderTestStatus = document.getElementById("maps-provider-test-status");
const saveProviderSecretsBtn = document.getElementById("save-provider-secrets-btn");
const providerSecretSaveStatus = document.getElementById("provider-secret-save-status");
let aiProviderTestRunning = false;

const AI_PROVIDERS = {
    gemini: { label: "Google Gemini", defaultModel: "gemini-2.5-flash" },
    openai: { label: "OpenAI", defaultModel: "gpt-5-mini" },
    anthropic: { label: "Anthropic Claude", defaultModel: "claude-sonnet-5-5" }
};

const MAPS_PROVIDERS = {
    google: { label: "Google Places", requiresKey: true },
    openstreetmap: { label: "OpenStreetMap Nominatim", requiresKey: false }
};

// Review these allowlisted destinations against the providers' official documentation
// at least every six months. Never add user-controlled values or credentials to them.
const PROVIDER_CREDENTIAL_LINKS_REVIEWED_ON = "2026-09-02";
const PROVIDER_CREDENTIAL_LINKS = Object.freeze({
    gemini: Object.freeze({
        label: "Manage Gemini API keys",
        url: "https://aistudio.google.com/app/apikey"
    }),
    openai: Object.freeze({
        label: "Manage OpenAI API keys",
        url: "https://platform.openai.com/api-keys"
    }),
    // Verified against Claude's official key setup documentation on 2026-10-12.
    anthropic: Object.freeze({
        label: "Manage Claude API keys",
        url: "https://platform.claude.com/settings/keys"
    }),
    google_maps: Object.freeze({
        label: "Manage Google Places API keys",
        url: "https://console.cloud.google.com/apis/credentials"
    })
});

const RESUME_EVIDENCE_GUIDANCE = {
    it: "Prioritize technologies, architecture, delivery projects, repositories, technical certifications, and demonstrable work.",
    technical_executive: "Prioritize leadership scope, transformation programs, board or advisory work, portfolios, and governance credentials.",
    general_professional: "Prioritize transferable skills, relevant projects, credentials, and work samples that support the target role.",
    federal: "Prioritize qualification evidence, detailed project scope, licenses, certifications, and work samples; include dates or hours only when known.",
    healthcare: "Prioritize active licenses, clinical or operational skills, compliance credentials, quality projects, and relevant work samples.",
    education: "Prioritize teaching credentials, curriculum projects, publications, lesson or course samples, research, and service.",
    sales: "Prioritize sales methods, territory or product projects, certifications, presentations, case studies, and verified portfolio outcomes.",
    trades_operations: "Prioritize trade licenses, safety certifications, equipment skills, completed projects, and photos or other work samples.",
    academic_cv: "Prioritize research skills, projects, publications, portfolios, credentials, datasets, talks, and other scholarly work samples.",
    cover_letter: "Prioritize the strongest skills, projects, credentials, and work samples that support a specific application narrative."
};

// Search Form Elements
const searchForm = document.getElementById("search-form");
const sKeywords = document.getElementById("s-keywords");
const sLocation = document.getElementById("s-location");
const refreshJobsBtn = document.getElementById("refresh-jobs-btn");
const cleanupJobsBtn = document.getElementById("cleanup-jobs-btn");
const jobsTableBody = document.querySelector("#jobs-table tbody");
const savedSearchSelect = document.getElementById("saved-search-select");
const deleteSavedSearchBtn = document.getElementById("delete-saved-search-btn");
const saveSearchCheckbox = document.getElementById("save-search-checkbox");
const savedSearchName = document.getElementById("saved-search-name");
const savedSearchFrequency = document.getElementById("saved-search-frequency");
const jobMinScore = document.getElementById("job-min-score");
const jobStatusFilter = document.getElementById("job-status-filter");
const jobSortOrder = document.getElementById("job-sort-order");
const advancedJobFilters = document.getElementById("advanced-job-filters");
const jobEmploymentFilter = document.getElementById("job-employment-filter");
const jobCommuteFilter = document.getElementById("job-commute-filter");
const jobMinAnnualCompensation = document.getElementById("job-min-annual-compensation");
const jobMinHourlyRate = document.getElementById("job-min-hourly-rate");
const jobShiftFilter = document.getElementById("job-shift-filter");
const jobMaxTravelFilter = document.getElementById("job-max-travel-filter");
const jobSponsorshipFilter = document.getElementById("job-sponsorship-filter");
const jobClearanceFilter = document.getElementById("job-clearance-filter");
const jobLicenseFilter = document.getElementById("job-license-filter");
const jobConditionsFilter = document.getElementById("job-conditions-filter");
const jobIncludeUnknown = document.getElementById("job-include-unknown");
const resetAdvancedJobFiltersBtn = document.getElementById("reset-advanced-job-filters");
const jobActiveFilterCount = document.getElementById("job-active-filter-count");
const advancedJobFilterControls = [
    jobEmploymentFilter, jobCommuteFilter, jobMinAnnualCompensation, jobMinHourlyRate,
    jobShiftFilter, jobMaxTravelFilter, jobSponsorshipFilter, jobClearanceFilter,
    jobLicenseFilter, jobConditionsFilter, jobIncludeUnknown
].filter(Boolean);
const providerAlerts = document.getElementById("provider-alerts");
const savedSearchAlerts = document.getElementById("saved-search-alerts");
const openSourceDiagnosticsBtn = document.getElementById("open-source-diagnostics-btn");
const sourceDiagnosticsCount = document.getElementById("source-diagnostics-count");
const openSourceCoverageBtn = document.getElementById("open-source-coverage-btn");
const sourceCoverageSummaryBadge = document.getElementById("source-coverage-summary-badge");
const zeroResultRecovery = document.getElementById("zero-result-recovery");
const openJobImportBtn = document.getElementById("open-job-import-btn");
const jobImportModal = document.getElementById("job-import-modal");
const jobImportForm = document.getElementById("job-import-form");
const jobImportUrl = document.getElementById("job-import-url");
const jobImportFields = document.getElementById("job-import-fields");
const jobImportMessage = document.getElementById("job-import-message");
const previewJobImportBtn = document.getElementById("preview-job-import-btn");
const saveJobImportBtn = document.getElementById("save-job-import-btn");
const jobImportCompany = document.getElementById("job-import-company");
const jobImportTitle = document.getElementById("job-import-title");
const jobImportLocation = document.getElementById("job-import-location");
const jobImportCompensation = document.getElementById("job-import-compensation");
const jobImportWorkArrangement = document.getElementById("job-import-work-arrangement");
const jobImportEmploymentType = document.getElementById("job-import-employment-type");
const jobImportDescription = document.getElementById("job-import-description");

// Logs Elements
const refreshLogsBtn = document.getElementById("refresh-logs-btn");
const logsTableBody = document.querySelector("#logs-table tbody");
const jobResultsStatus = document.getElementById("job-results-status");
const applicationResultsStatus = document.getElementById("application-results-status");

// Dashboard insight elements
const applicationInsightsDimension = document.getElementById("application-insights-dimension");
const applicationInsightsBody = document.getElementById("application-insights-body");
const applicationInsightsGroupHeading = document.getElementById("application-insights-group-heading");
const applicationInsightsNote = document.getElementById("application-insights-note");

// Modals
const tailorModal = document.getElementById("tailor-modal");
const closeTailorModalBtns = [
    document.getElementById("close-tailor-modal"),
    document.getElementById("close-tailor-modal-btn")
].filter(Boolean);
const modalTabBtns = document.querySelectorAll(".modal-tab-btn");
const modalTabContents = document.querySelectorAll(".modal-tab-content");
const tailoredResumeDisplay = document.getElementById("tailored-resume-display");
const coverLetterDisplay = document.getElementById("cover-letter-display");
const saveMaterialsBtn = document.getElementById("save-materials-btn");
const downloadResumeBtn = document.getElementById("download-resume-btn");
const downloadResumeDocxBtn = document.getElementById("download-resume-docx-btn");
const downloadCoverLetterBtn = document.getElementById("download-cover-letter-btn");
const downloadCoverLetterPdfBtn = document.getElementById("download-cover-letter-pdf-btn");
const openManualApplicationBtn = document.getElementById("open-manual-application-btn");
const markAppliedFromMaterialsBtn = document.getElementById("mark-applied-from-materials-btn");
const materialsActionStatus = document.getElementById("materials-action-status");

const loadingModal = document.getElementById("loading-modal");
const loadingTitle = document.getElementById("loading-title");
const loadingSubtitle = document.getElementById("loading-subtitle");
const loadingActions = document.getElementById("loading-actions");
const stopLoadingBtn = document.getElementById("stop-loading-btn");

const cleanupModal = document.getElementById("cleanup-modal");
const closeCleanupModalBtns = [
    document.getElementById("close-cleanup-modal"),
    document.getElementById("close-cleanup-modal-btn")
].filter(Boolean);
const archiveUntouchedBtn = document.getElementById("archive-untouched-btn");
const deleteUntouchedBtn = document.getElementById("delete-untouched-btn");
const deleteDependentBtn = document.getElementById("delete-dependent-btn");
const restoreArchivedBtn = document.getElementById("restore-archived-btn");
const suppressionCount = document.getElementById("suppression-count");
const suppressionList = document.getElementById("suppression-list");
const suppressionEmpty = document.getElementById("suppression-empty");
const clearAllSuppressionsBtn = document.getElementById("clear-all-suppressions-btn");
const sourceDiagnosticsModal = document.getElementById("source-diagnostics-modal");
const sourceCoverageModal = document.getElementById("source-coverage-modal");
const sourceCoverageLoading = document.getElementById("source-coverage-loading");
const sourceCoverageStatusList = document.getElementById("source-coverage-status-list");
const searchProviderSecretsForm = document.getElementById("search-provider-secrets-form");
const saveSearchSecretsBtn = document.getElementById("save-search-secrets-btn");
const searchSecretsSaveStatus = document.getElementById("search-secrets-save-status");
const jobMatchDetailsModal = document.getElementById("job-match-details-modal");
const jobMatchDetailsSubtitle = document.getElementById("job-match-details-subtitle");
const jobMatchDetailsBody = document.getElementById("job-match-details-body");
const sourceDiagnosticsList = document.getElementById("source-diagnostics-list");
const sourceDiagnosticsEmpty = document.getElementById("source-diagnostics-empty");
const clearSourceDiagnosticsBtn = document.getElementById("clear-source-diagnostics-btn");
const exportSourceDiagnosticsBtn = document.getElementById("export-source-diagnostics-btn");
const prepareMaintainerReportBtn = document.getElementById("prepare-maintainer-report-btn");
const closeSourceDiagnosticsBtns = [
    document.getElementById("close-source-diagnostics-modal"),
    document.getElementById("close-source-diagnostics-modal-btn")
].filter(Boolean);
const maintainerReportModal = document.getElementById("maintainer-report-modal");
const maintainerReportSummary = document.getElementById("maintainer-report-summary");
const maintainerReportPreview = document.getElementById("maintainer-report-preview");
const maintainerReportStatus = document.getElementById("maintainer-report-status");
const copyMaintainerReportBtn = document.getElementById("copy-maintainer-report-btn");
const openGithubReportBtn = document.getElementById("open-github-report-btn");
const closeMaintainerReportBtns = [
    document.getElementById("close-maintainer-report-modal"),
    document.getElementById("close-maintainer-report-modal-btn")
].filter(Boolean);
const lifecycleModal = document.getElementById("lifecycle-modal");
const lifecycleForm = document.getElementById("lifecycle-form");
const lifecycleStatus = document.getElementById("lifecycle-status");
const lifecycleAppliedOn = document.getElementById("lifecycle-applied-on");
const lifecycleMethod = document.getElementById("lifecycle-method");
const lifecycleFollowUp = document.getElementById("lifecycle-follow-up");
const lifecycleAppliedCalendar = document.getElementById("lifecycle-applied-calendar");
const lifecycleFollowUpCalendar = document.getElementById("lifecycle-follow-up-calendar");
const lifecycleNotes = document.getElementById("lifecycle-notes");
const lifecycleError = document.getElementById("lifecycle-error");
const undoLifecycleBtn = document.getElementById("undo-lifecycle-btn");
const saveLifecycleBtn = document.getElementById("save-lifecycle-btn");
const baseResumeHistoryModal = document.getElementById("base-resume-history-modal");
const baseResumeHistorySubtitle = document.getElementById("base-resume-history-subtitle");
const baseResumeVersionList = document.getElementById("base-resume-version-list");
const baseResumeVersionPreviewTitle = document.getElementById("base-resume-version-preview-title");
const baseResumeVersionPreviewContent = document.getElementById("base-resume-version-preview-content");
const restoreBaseResumeVersionBtn = document.getElementById("restore-base-resume-version-btn");
const closeBaseResumeHistoryBtns = [
    document.getElementById("close-base-resume-history-modal"),
    document.getElementById("close-base-resume-history-modal-btn")
].filter(Boolean);
const interviewPrepModal = document.getElementById("interview-prep-modal");
const interviewPrepBody = document.querySelector("#interview-prep-modal .interview-prep-body");
const interviewPrepJobLabel = document.getElementById("interview-prep-job-label");
const interviewPrepContent = document.getElementById("interview-prep-content");
const interviewPrepSaveStatus = document.getElementById("interview-prep-save-status");
const interviewPrepCharacterCount = document.getElementById("interview-prep-character-count");
const generateInterviewPrepBtn = document.getElementById("generate-interview-prep-btn");
const saveInterviewPrepBtn = document.getElementById("save-interview-prep-btn");
const downloadInterviewPrepBtn = document.getElementById("download-interview-prep-btn");
const printInterviewPrepBtn = document.getElementById("print-interview-prep-btn");
const interviewPrepPrint = document.getElementById("interview-prep-print");
const interviewPrepPrintTitle = document.getElementById("interview-prep-print-title");
const interviewPrepPrintContent = document.getElementById("interview-prep-print-content");
const engagementModal = document.getElementById("engagement-modal");
const engagementBody = document.querySelector("#engagement-modal .modal-body");
const engagementJobLabel = document.getElementById("engagement-job-label");
const engagementForm = document.getElementById("engagement-form");
const engagementFormTitle = document.getElementById("engagement-form-title");
const engagementFormStatus = document.getElementById("engagement-form-status");
const engagementId = document.getElementById("engagement-id");
const engagementType = document.getElementById("engagement-type");
const engagementName = document.getElementById("engagement-name");
const engagementOrganization = document.getElementById("engagement-organization");
const engagementContact = document.getElementById("engagement-contact");
const engagementStatus = document.getElementById("engagement-status");
const engagementActivityOn = document.getElementById("engagement-activity-on");
const engagementNextActionOn = document.getElementById("engagement-next-action-on");
const engagementNotes = document.getElementById("engagement-notes");
const engagementCount = document.getElementById("engagement-count");
const engagementEmpty = document.getElementById("engagement-empty");
const engagementList = document.getElementById("engagement-list");
const cancelEngagementEditBtn = document.getElementById("cancel-engagement-edit-btn");
const closeEngagementBtns = [
    document.getElementById("close-engagement-modal"),
    document.getElementById("close-engagement-modal-btn")
].filter(Boolean);
const openFullBackupBtn = document.getElementById("open-full-backup-btn");
const fullBackupModal = document.getElementById("full-backup-modal");
const fullBackupForm = document.getElementById("full-backup-form");
const fullBackupPassword = document.getElementById("full-backup-password");
const fullBackupConfirmPassword = document.getElementById("full-backup-confirm-password");
const openFullRestoreBtn = document.getElementById("open-full-restore-btn");
const fullRestoreModal = document.getElementById("full-restore-modal");
const fullRestoreForm = document.getElementById("full-restore-form");
const fullRestoreFile = document.getElementById("full-restore-file");
const fullRestorePassword = document.getElementById("full-restore-password");
const fullRestoreConfirmReplace = document.getElementById("full-restore-confirm-replace");
const openAccountErasureBtn = document.getElementById("open-account-erasure-btn");
const accountErasureModal = document.getElementById("account-erasure-modal");
const accountErasureForm = document.getElementById("account-erasure-form");
const accountErasureConfirmation = document.getElementById("account-erasure-confirmation");
const accountErasureAcknowledgement = document.getElementById("account-erasure-acknowledgement");
const accountErasureStatus = document.getElementById("account-erasure-status");
const requestAccountErasureBtn = document.getElementById("request-account-erasure-btn");

// Initialize on Load
document.addEventListener("DOMContentLoaded", () => {
    setInterfaceLanguage("en");
    setupAccessibility();
    setupAccessibleModals();
    setupTabSwitching();
    setupPasswordToggle();
    setupCredentialManagementLinks();

    // Attach form and click listeners
    bindEvent(profileForm, "submit", saveProfile);
    bindEvent(providerSecretsForm, "submit", saveProviderSecrets);
    bindEvent(pInterfaceLanguage, "change", () => setInterfaceLanguage(pInterfaceLanguage.value));
    bindEvent(pAiProvider, "change", handleAIProviderChange);
    bindEvent(pAiModel, "input", markAIProviderSettingsDirty);
    bindEvent(pApiKey, "input", handleProviderSecretInput);
    bindEvent(pOpenAIApiKey, "input", handleProviderSecretInput);
    bindEvent(pAnthropicApiKey, "input", handleProviderSecretInput);
    bindEvent(testAIProviderBtn, "click", testSavedAIProvider);
    bindEvent(pMapsProvider, "change", handleMapsProviderChange);
    bindEvent(pGoogleApiKey, "input", handleProviderSecretInput);
    bindEvent(testMapsProviderBtn, "click", testSavedMapsProvider);
    bindEvent(resumeFileUpload, "change", handleResumeUpload);
    bindEvent(pResume, "input", updateBaseResumeActions);
    bindEvent(pResumeMode, "change", updateProfessionalEvidenceSummary);
    Object.values(professionalEvidenceFields).forEach(field => bindEvent(field, "input", updateProfessionalEvidenceSummary));
    bindEvent(baseResumeSelect, "change", selectBaseResume);
    bindEvent(newBaseResumeBtn, "click", startNewBaseResume);
    bindEvent(duplicateBaseResumeBtn, "click", beginBaseResumeCopy);
    bindEvent(baseResumeHistoryBtn, "click", showBaseResumeHistory);
    bindEvent(deleteBaseResumeBtn, "click", removeBaseResume);
    closeBaseResumeHistoryBtns.forEach(btn => btn.addEventListener("click", hideBaseResumeHistory));
    bindEvent(restoreBaseResumeVersionBtn, "click", restoreSelectedBaseResumeVersion);
    bindEvent(searchForm, "submit", searchJobs);
    bindEvent(sKeywords, "input", scheduleSearchTitlePlan);
    bindEvent(sLocation, "input", scheduleSearchTitlePlan);
    bindEvent(document.getElementById("s-title-alternatives"), "change", scheduleSearchTitlePlan);
    bindEvent(document.getElementById("s-search-scope"), "change", scheduleSearchTitlePlan);
    bindEvent(document.getElementById("s-expand-metro"), "change", scheduleSearchTitlePlan);
    bindEvent(document.getElementById("s-remote-only"), "change", scheduleSearchTitlePlan);
    bindEvent(openSourceCoverageBtn, "click", openSourceCoverageModal);
    bindEvent(document.getElementById("close-source-coverage-modal"), "click", hideSourceCoverageModal);
    bindEvent(document.getElementById("close-source-coverage-modal-btn"), "click", hideSourceCoverageModal);
    bindEvent(document.getElementById("close-job-match-details-modal"), "click", hideJobMatchDetailsModal);
    bindEvent(document.getElementById("close-job-match-details-modal-btn"), "click", hideJobMatchDetailsModal);
    bindEvent(searchProviderSecretsForm, "submit", saveSearchProviderSecrets);
    searchProviderSecretsForm?.querySelectorAll("input")?.forEach(input => {
        bindEvent(input, "input", updateSearchSecretSaveAvailability);
    });
    bindEvent(refreshJobsBtn, "click", loadJobs);
    bindEvent(cleanupJobsBtn, "click", showCleanupPreview);
    bindEvent(openJobImportBtn, "click", showJobImportModal);
    bindEvent(previewJobImportBtn, "click", previewJobImport);
    bindEvent(jobImportForm, "submit", saveJobImport);
    bindEvent(jobImportUrl, "input", invalidateJobImportPreview);
    bindEvent(document.getElementById("close-job-import-modal"), "click", hideJobImportModal);
    bindEvent(document.getElementById("cancel-job-import-btn"), "click", hideJobImportModal);
    bindEvent(refreshLogsBtn, "click", loadLogs);
    bindEvent(applicationInsightsDimension, "change", renderApplicationInsights);
    bindEvent(document.getElementById("close-interview-prep-modal"), "click", requestCloseInterviewPrep);
    bindEvent(document.getElementById("cancel-interview-prep-btn"), "click", requestCloseInterviewPrep);
    bindEvent(interviewPrepContent, "input", updateInterviewPrepMeta);
    bindEvent(generateInterviewPrepBtn, "click", generateInterviewPreparation);
    bindEvent(saveInterviewPrepBtn, "click", saveInterviewPreparation);
    bindEvent(downloadInterviewPrepBtn, "click", downloadInterviewPreparation);
    bindEvent(printInterviewPrepBtn, "click", printInterviewPreparation);
    bindEvent(engagementForm, "submit", saveEngagementRecord);
    bindEvent(cancelEngagementEditBtn, "click", resetEngagementForm);
    closeEngagementBtns.forEach(btn => btn.addEventListener("click", hideEngagementTracker));
    bindEvent(openFullBackupBtn, "click", showFullBackupModal);
    bindEvent(fullBackupForm, "submit", createFullBackup);
    bindEvent(document.getElementById("close-full-backup-modal"), "click", hideFullBackupModal);
    bindEvent(document.getElementById("cancel-full-backup-btn"), "click", hideFullBackupModal);
    bindEvent(openFullRestoreBtn, "click", showFullRestoreModal);
    bindEvent(fullRestoreForm, "submit", restoreFullBackup);
    bindEvent(document.getElementById("close-full-restore-modal"), "click", hideFullRestoreModal);
    bindEvent(document.getElementById("cancel-full-restore-btn"), "click", hideFullRestoreModal);
    bindEvent(openAccountErasureBtn, "click", showAccountErasureModal);
    bindEvent(accountErasureForm, "submit", requestAccountErasure);
    bindEvent(document.getElementById("close-account-erasure-modal"), "click", hideAccountErasureModal);
    bindEvent(document.getElementById("cancel-account-erasure-btn"), "click", hideAccountErasureModal);
    window.addEventListener("afterprint", finishInterviewPrepPrint);
    
    // Modal controls
    closeTailorModalBtns.forEach(btn => btn.addEventListener("click", hideTailorModal));
    setupModalTabs();
    bindEvent(saveMaterialsBtn, "click", saveTailoredMaterials);
    bindEvent(markAppliedFromMaterialsBtn, "click", openLifecycleEditorFromMaterials);
    bindEvent(tailoredResumeDisplay, "input", clearMaterialsActionStatus);
    bindEvent(coverLetterDisplay, "input", clearMaterialsActionStatus);
    closeCleanupModalBtns.forEach(btn => btn.addEventListener("click", hideCleanupModal));
    bindEvent(archiveUntouchedBtn, "click", () => runCleanupAction("archive"));
    bindEvent(deleteUntouchedBtn, "click", () => runCleanupAction("delete"));
    bindEvent(deleteDependentBtn, "click", () => runCleanupAction("delete_with_dependents"));
    bindEvent(restoreArchivedBtn, "click", () => runCleanupAction("restore"));
    bindEvent(clearAllSuppressionsBtn, "click", clearAllJobSuppressions);
    bindEvent(openSourceDiagnosticsBtn, "click", showSourceDiagnostics);
    closeSourceDiagnosticsBtns.forEach(btn => btn.addEventListener("click", hideSourceDiagnostics));
    bindEvent(clearSourceDiagnosticsBtn, "click", clearSourceDiagnostics);
    bindEvent(prepareMaintainerReportBtn, "click", showMaintainerReport);
    closeMaintainerReportBtns.forEach(btn => btn.addEventListener("click", hideMaintainerReport));
    bindEvent(copyMaintainerReportBtn, "click", copyMaintainerReport);
    bindEvent(lifecycleForm, "submit", saveLifecycleChange);
    bindEvent(document.getElementById("close-lifecycle-modal"), "click", hideLifecycleModal);
    bindEvent(document.getElementById("cancel-lifecycle-btn"), "click", hideLifecycleModal);
    bindEvent(undoLifecycleBtn, "click", undoLifecycleChange);
    bindEvent(document.getElementById("lifecycle-applied-calendar-btn"), "click", () => openDatePicker(lifecycleAppliedCalendar));
    bindEvent(document.getElementById("lifecycle-follow-up-calendar-btn"), "click", () => openDatePicker(lifecycleFollowUpCalendar));
    bindEvent(lifecycleAppliedCalendar, "change", () => lifecycleAppliedOn.value = formatDisplayDate(lifecycleAppliedCalendar.value));
    bindEvent(lifecycleFollowUpCalendar, "change", () => lifecycleFollowUp.value = formatDisplayDate(lifecycleFollowUpCalendar.value));
    bindEvent(savedSearchSelect, "change", selectSavedSearch);
    bindEvent(deleteSavedSearchBtn, "click", deleteSelectedSavedSearch);
    bindEvent(jobMinScore, "change", renderFilteredJobs);
    bindEvent(jobStatusFilter, "change", renderFilteredJobs);
    bindEvent(jobSortOrder, "change", renderFilteredJobs);
    advancedJobFilterControls.forEach(control => {
        const eventName = control.matches('input[type="number"]') ? "input" : "change";
        bindEvent(control, eventName, renderFilteredJobs);
    });
    bindEvent(resetAdvancedJobFiltersBtn, "click", resetAdvancedJobFilters);
    bindEvent(stopLoadingBtn, "click", stopActiveLoadingOperation);

    configureSessionControls();
    loadProfile();
    loadSavedSearches();
    void updateSearchTitlePlan();
    checkDueSavedSearches();
    loadJobs();
    loadLogs();
    loadApplicationInsights();
    refreshSourceDiagnosticCount();
    refreshSourceCoverageSummary();
    startSearchStatusPolling();
});

async function configureSessionControls() {
    if (!sessionSignout) return;
    try {
        const response = await fetch(`${API_URL}/api/session`, { cache: "no-store" });
        if (!response.ok) return;
        const session = await response.json();
        if (typeof session.logout_csrf === "string") {
            let csrf = sessionSignout.querySelector('input[name="csrf"]');
            if (!csrf) {
                csrf = document.createElement("input");
                csrf.type = "hidden"; csrf.name = "csrf";
                sessionSignout.appendChild(csrf);
            }
            csrf.value = session.logout_csrf;
        }
        sessionSignout.hidden = session.authentication !== "workos" || !session.authenticated;
        const securityAvailable = session.authentication === "workos" && session.authenticated
            && session.authenticator_setup_available === true;
        const securityLink = document.getElementById("account-security-link");
        const securityInvitation = document.getElementById("authenticator-invitation");
        if (securityLink) securityLink.hidden = !securityAvailable;
        if (securityInvitation) securityInvitation.hidden = !securityAvailable || securityInvitation.dataset.dismissed === "true";
        if (openAccountErasureBtn) {
            openAccountErasureBtn.hidden = session.authentication !== "workos"
                || !session.authenticated
                || session.account_erasure_available !== true;
        }
    } catch (error) {
        console.warn("Session controls are unavailable.");
    }
}

document.getElementById("dismiss-authenticator-invitation")?.addEventListener("click", () => {
    const invitation = document.getElementById("authenticator-invitation");
    invitation.dataset.dismissed = "true";
    invitation.hidden = true;
    document.getElementById("p-interface-language")?.focus();
});

function bindEvent(element, eventName, handler) {
    if (element) element.addEventListener(eventName, handler);
}

function createElement(tag, className = "", textContent = null) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (textContent !== null) element.textContent = textContent;
    if (tag === "i" && className.includes("fa-")) element.setAttribute("aria-hidden", "true");
    return element;
}

function createActionButton(label, iconClass, className, handler, title = "") {
    const button = createElement("button", className);
    button.type = "button";
    if (title) {
        button.title = title;
        button.setAttribute("aria-label", title);
    }
    button.appendChild(createElement("i", iconClass));
    if (label) button.appendChild(document.createTextNode(` ${label}`));
    button.addEventListener("click", handler);
    return button;
}

function renderEmptyTableState(tableBody, columnCount, iconClass, message) {
    const row = createElement("tr");
    const cell = createElement("td", "table-empty-state");
    cell.colSpan = columnCount;
    cell.append(createElement("i", iconClass), createElement("p", "", message));
    row.appendChild(cell);
    tableBody.replaceChildren(row);
}

const MODAL_FOCUS_SELECTOR = [
    "a[href]", "button:not([disabled])", "input:not([disabled]):not([type='hidden'])",
    "select:not([disabled])", "textarea:not([disabled])", "summary",
    "[tabindex]:not([tabindex='-1'])"
].join(",");

function announce(message) {
    if (!appAnnouncer) return;
    appAnnouncer.textContent = "";
    window.setTimeout(() => {
        appAnnouncer.textContent = message;
    }, 0);
}

function updateNavigationOrientation() {
    if (!navMenu) return;
    navMenu.setAttribute(
        "aria-orientation",
        window.matchMedia("(max-width: 900px)").matches ? "horizontal" : "vertical"
    );
}

function setupAccessibility() {
    document.querySelectorAll("i[class*='fa-']").forEach(icon => icon.setAttribute("aria-hidden", "true"));
    updateNavigationOrientation();
    window.addEventListener("resize", updateNavigationOrientation);
}

function modalFocusableElements(modal) {
    return Array.from(modal.querySelectorAll(MODAL_FOCUS_SELECTOR)).filter(element => (
        !element.closest("[inert]") && element.getClientRects().length > 0
    ));
}

function openAccessibleModal(modal, initialFocus = null) {
    if (!modal || modalStack.some(entry => entry.modal === modal)) return;
    const previous = modalStack.at(-1)?.modal;
    if (previous) {
        previous.inert = true;
        previous.setAttribute("aria-hidden", "true");
    }
    const activeElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    modalStack.push({ modal, returnFocus: activeElement });
    if (appContainer) appContainer.inert = true;
    document.body.classList.add("modal-open");
    modal.classList.add("active");
    modal.inert = false;
    modal.setAttribute("aria-hidden", "false");
    window.setTimeout(() => {
        const requested = typeof initialFocus === "function" ? initialFocus() : initialFocus;
        const target = requested || modalFocusableElements(modal)[0] || modal;
        target.focus({ preventScroll: true });
    }, 0);
}

function closeAccessibleModal(modal, restoreFocus = true) {
    if (!modal) return;
    const index = modalStack.findIndex(entry => entry.modal === modal);
    const record = index >= 0 ? modalStack[index] : null;
    const wasTop = index === modalStack.length - 1;
    modal.classList.remove("active");
    modal.inert = true;
    modal.setAttribute("aria-hidden", "true");
    if (index >= 0) modalStack.splice(index, 1);
    if (!wasTop) return;

    const previous = modalStack.at(-1)?.modal;
    if (previous) {
        previous.inert = false;
        previous.setAttribute("aria-hidden", "false");
    } else {
        if (appContainer) appContainer.inert = false;
        document.body.classList.remove("modal-open");
    }
    if (restoreFocus) {
        window.setTimeout(() => {
            if (record?.returnFocus?.isConnected && !record.returnFocus.closest("[inert]")) {
                record.returnFocus.focus({ preventScroll: true });
            } else if (previous) {
                (modalFocusableElements(previous)[0] || previous).focus({ preventScroll: true });
            }
        }, 0);
    }
}

function handleModalKeydown(event) {
    const modal = modalStack.at(-1)?.modal;
    if (!modal) return;
    if (event.key === "Escape") {
        const dismiss = modalDismissHandlers.get(modal);
        if (dismiss) {
            event.preventDefault();
            dismiss();
        }
        return;
    }
    if (event.key !== "Tab") return;
    const focusable = modalFocusableElements(modal);
    if (!focusable.length) {
        event.preventDefault();
        modal.focus();
        return;
    }
    const first = focusable[0];
    const last = focusable.at(-1);
    if (event.shiftKey && (document.activeElement === first || !modal.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !modal.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
    }
}

function setupAccessibleModals() {
    document.querySelectorAll(".modal").forEach(modal => {
        modal.inert = true;
        modal.setAttribute("aria-hidden", "true");
        modal.tabIndex = -1;
    });
    [
        [fullBackupModal, hideFullBackupModal],
        [fullRestoreModal, hideFullRestoreModal],
        [jobImportModal, hideJobImportModal],
        [sourceDiagnosticsModal, hideSourceDiagnostics],
        [sourceCoverageModal, hideSourceCoverageModal],
        [jobMatchDetailsModal, hideJobMatchDetailsModal],
        [maintainerReportModal, hideMaintainerReport],
        [cleanupModal, hideCleanupModal],
        [tailorModal, hideTailorModal],
        [lifecycleModal, hideLifecycleModal],
        [baseResumeHistoryModal, hideBaseResumeHistory],
        [interviewPrepModal, requestCloseInterviewPrep],
        [engagementModal, hideEngagementTracker]
    ].forEach(([modal, dismiss]) => {
        if (modal) modalDismissHandlers.set(modal, dismiss);
    });
    document.addEventListener("keydown", handleModalKeydown);
}

function safeHttpUrl(value) {
    try {
        const parsed = new URL(value);
        return ["http:", "https:"].includes(parsed.protocol) ? parsed : null;
    } catch {
        return null;
    }
}

function todayIsoDate() {
    const now = new Date();
    const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 10);
}

function formatDisplayDate(isoDate) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate || "");
    return match ? `${match[2]}/${match[3]}/${match[1]}` : "";
}

function parseDateEntry(value, fieldLabel, required = false) {
    const text = String(value || "").trim();
    if (!text && !required) return null;
    let year, month, day;
    let match = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(text);
    if (match) [, year, month, day] = match;
    else {
        match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text);
        if (match) [, month, day, year] = match;
    }
    if (!match) throw new Error(`${fieldLabel} must use MM/DD/YYYY or YYYY-MM-DD.`);
    const iso = `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    const parsed = new Date(`${iso}T00:00:00`);
    if (Number.isNaN(parsed.getTime()) || parsed.getFullYear() !== Number(year) || parsed.getMonth() + 1 !== Number(month) || parsed.getDate() !== Number(day)) {
        throw new Error(`${fieldLabel} is not a valid calendar date.`);
    }
    return iso;
}

function openDatePicker(input) {
    if (!input) return;
    if (typeof input.showPicker === "function") input.showPicker();
    else input.click();
}

function clearLifecycleError() {
    lifecycleError.textContent = "";
    lifecycleError.hidden = true;
}

function showLifecycleError(message) {
    lifecycleError.textContent = String(message || "Could not update application status.");
    lifecycleError.hidden = false;
    window.setTimeout(() => lifecycleError.focus({ preventScroll: true }), 0);
}

function openLifecycleEditor(jobId, { fromMaterials = false } = {}) {
    const job = currentJobs.get(Number(jobId));
    if (!job) return;
    lifecycleJobId = Number(jobId);
    lifecycleOpenedFromMaterials = fromMaterials;
    clearLifecycleError();
    const isPreApplication = ["matched", "tailored", "form_filled", "submitted"].includes(job.status);
    document.getElementById("lifecycle-modal-title").innerText = isPreApplication ? "Mark Job as Applied" : "Update Application Status";
    document.getElementById("lifecycle-job-label").innerText = `${job.company} — ${job.title}`;
    lifecycleStatus.value = isPreApplication ? "applied" : job.status;
    lifecycleAppliedOn.value = formatDisplayDate(job.date_applied || todayIsoDate());
    lifecycleAppliedCalendar.value = job.date_applied || todayIsoDate();
    const storedMethod = (job.application_method || "").replace(/^manual:/, "");
    lifecycleMethod.value = ["company_site", "job_board", "email", "recruiter", "referral", "other"].includes(storedMethod)
        ? storedMethod : "company_site";
    lifecycleFollowUp.value = formatDisplayDate(job.follow_up_date || "");
    lifecycleFollowUpCalendar.value = job.follow_up_date || "";
    lifecycleNotes.value = job.notes || "";
    openAccessibleModal(lifecycleModal, lifecycleStatus);
}

function openLifecycleEditorFromMaterials() {
    if (!selectedMaterialsJobId) return;
    if (hasUnsavedMaterialEdits()) {
        showMaterialsActionStatus("Save your resume and cover-letter edits before marking this job applied.");
        return;
    }
    openLifecycleEditor(selectedMaterialsJobId, { fromMaterials: true });
}

function hideLifecycleModal() {
    closeAccessibleModal(lifecycleModal);
    lifecycleJobId = null;
    lifecycleOpenedFromMaterials = false;
    clearLifecycleError();
}

function closeLifecycleAfterSuccessfulSave() {
    const closeMaterials = lifecycleOpenedFromMaterials;
    closeAccessibleModal(lifecycleModal, !closeMaterials);
    if (closeMaterials) closeAccessibleModal(tailorModal);
    lifecycleJobId = null;
    lifecycleOpenedFromMaterials = false;
    clearLifecycleError();
}

async function saveLifecycleChange(event) {
    event.preventDefault();
    if (!lifecycleJobId || lifecycleSaveInFlight) return;
    const updatedJobId = lifecycleJobId;
    const appliedStatuses = ["applied", "interview", "offer", "rejected", "withdrawn", "closed"];
    let payload;
    clearLifecycleError();
    try {
        payload = {
            status: lifecycleStatus.value,
            applied_on: appliedStatuses.includes(lifecycleStatus.value) ? parseDateEntry(lifecycleAppliedOn.value, "Application date", true) : null,
            method: lifecycleMethod.value || null,
            notes: lifecycleNotes.value.trim() || null,
            follow_up_on: parseDateEntry(lifecycleFollowUp.value, "Follow-up date")
        };
    } catch (error) {
        showLifecycleError(error.message);
        return;
    }
    lifecycleSaveInFlight = true;
    saveLifecycleBtn.disabled = true;
    showLoading("Saving Application Status...", "Recording the lifecycle change and audit history.");
    let result;
    try {
        const response = await fetch(`${API_URL}/api/jobs/${lifecycleJobId}/lifecycle`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        try {
            result = await response.json();
        } catch {
            throw new Error("Could not update application status.");
        }
        if (!response.ok) throw new Error(result.detail || "Could not update application status.");
    } catch (error) {
        hideLoading();
        showLifecycleError(error.message);
        lifecycleSaveInFlight = false;
        saveLifecycleBtn.disabled = false;
        return;
    }
    hideLoading();
    closeLifecycleAfterSuccessfulSave();
    lifecycleSaveInFlight = false;
    saveLifecycleBtn.disabled = false;
    await Promise.all([loadJobs({ revealJobId: updatedJobId }), loadLogs(), updateDashboardStats()]);
    const savedStatus = String(result.status || payload.status).replaceAll("_", " ");
    logActivity("Application Status Updated", `Status changed to ${savedStatus}.`, "success");
}

async function undoLifecycleChange() {
    if (!lifecycleJobId || !confirm("Undo the most recent recorded status change for this job?")) return;
    try {
        const response = await fetch(`${API_URL}/api/jobs/${lifecycleJobId}/lifecycle/undo`, { method: "POST" });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "No status change is available to undo.");
        hideLifecycleModal();
        await Promise.all([loadJobs(), loadLogs(), updateDashboardStats()]);
        logActivity("Application Status Restored", `Restored status to ${result.status.replaceAll("_", " ")}.`, "success");
    } catch (error) {
        alert(error.message);
    }
}

// Tab Switching Setup
function setupTabSwitching() {
    navButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            const tabId = btn.getAttribute("data-tab");
            switchTab(tabId);
        });
        btn.addEventListener("keydown", event => {
            const buttons = Array.from(navButtons);
            const currentIndex = buttons.indexOf(btn);
            let nextIndex = null;
            if (["ArrowRight", "ArrowDown"].includes(event.key)) nextIndex = (currentIndex + 1) % buttons.length;
            if (["ArrowLeft", "ArrowUp"].includes(event.key)) nextIndex = (currentIndex - 1 + buttons.length) % buttons.length;
            if (event.key === "Home") nextIndex = 0;
            if (event.key === "End") nextIndex = buttons.length - 1;
            if (nextIndex === null) return;
            event.preventDefault();
            buttons[nextIndex].focus();
            switchTab(buttons[nextIndex].getAttribute("data-tab"));
        });
    });
}

function translatedTabTitles() {
    return {
        dashboard: { title: t("page.dashboard.title"), sub: t("page.dashboard.subtitle") },
        profile: { title: t("page.profile.title"), sub: t("page.profile.subtitle") },
        search: { title: t("page.search.title"), sub: t("page.search.subtitle") },
        logs: { title: t("page.logs.title"), sub: t("page.logs.subtitle") }
    };
}

function updateCurrentTabHeading(announceSelection = false) {
    const tab = translatedTabTitles()[currentTab] || translatedTabTitles().dashboard;
    pageTitle.innerText = tab.title;
    pageSubtitle.innerText = tab.sub;
    if (announceSelection) announce(t("page.selected", { title: tab.title }));
}

function setInterfaceLanguage(language) {
    const normalized = i18n.setLanguage(language);
    if (pInterfaceLanguage) pInterfaceLanguage.value = normalized;
    updateCurrentTabHeading();
    updateStartupActivity(loadedProfile);
    updateProfessionalEvidenceSummary();
    if (!pName?.value.trim()) userDisplayName.innerText = t("common.candidate");
    if (savedSearchSelect?.options[0] && !savedSearchSelect.options[0].value) {
        savedSearchSelect.options[0].textContent = t("search.saved.select");
    }
    if (loadedJobs.length) renderFilteredJobs();
}

function switchTab(tabId) {
    currentTab = tabId;
    
    // Update nav buttons active state
    navButtons.forEach(btn => {
        if (btn.getAttribute("data-tab") === tabId) {
            btn.classList.add("active");
            btn.setAttribute("aria-selected", "true");
            btn.tabIndex = 0;
        } else {
            btn.classList.remove("active");
            btn.setAttribute("aria-selected", "false");
            btn.tabIndex = -1;
        }
    });
    
    // Update tab panes active state
    tabPanes.forEach(pane => {
        if (pane.id === `tab-${tabId}`) {
            pane.classList.add("active");
            pane.setAttribute("aria-hidden", "false");
            pane.inert = false;
        } else {
            pane.classList.remove("active");
            pane.setAttribute("aria-hidden", "true");
            pane.inert = true;
        }
    });
    
    updateCurrentTabHeading(true);
    
    // Reload data contextually
    if (tabId === "dashboard") {
        updateDashboardStats();
    } else if (tabId === "search") {
        loadJobs();
    } else if (tabId === "logs") {
        loadLogs();
    }
}

// Password Visibility Toggle
function setupPasswordToggle() {
    [
        [toggleApiVisibilityBtn, pApiKey, "Gemini API key"],
        [toggleOpenAIApiVisibilityBtn, pOpenAIApiKey, "OpenAI API key"],
        [toggleAnthropicApiVisibilityBtn, pAnthropicApiKey, "Claude API key"],
        [toggleGoogleApiVisibilityBtn, pGoogleApiKey, "Google Places API key"]
    ].forEach(([button, input, label]) => {
        if (!button || !input) return;
        button.setAttribute("aria-label", `Show ${label}`);
        button.addEventListener("click", () => {
            const type = input.getAttribute("type") === "password" ? "text" : "password";
            input.setAttribute("type", type);
            const icon = button.querySelector("i");
            icon.className = type === "password" ? "fa-solid fa-eye" : "fa-solid fa-eye-slash";
            icon.setAttribute("aria-hidden", "true");
            button.setAttribute("aria-label", `${type === "password" ? "Show" : "Hide"} ${label}`);
        });
    });
}

// Modal tab controls
function setupModalTabs() {
    modalTabBtns.forEach(btn => {
        const selectModalTab = () => {
            const target = btn.getAttribute("data-modal-tab");
            modalTabBtns.forEach(b => {
                b.classList.remove("active");
                b.setAttribute("aria-selected", "false");
                b.tabIndex = -1;
            });
            btn.classList.add("active");
            btn.setAttribute("aria-selected", "true");
            btn.tabIndex = 0;
            modalTabContents.forEach(content => {
                if (content.id === `modal-tab-${target}`) {
                    content.classList.add("active");
                    content.setAttribute("aria-hidden", "false");
                    content.inert = false;
                } else {
                    content.classList.remove("active");
                    content.setAttribute("aria-hidden", "true");
                    content.inert = true;
                }
            });
        };
        btn.addEventListener("click", selectModalTab);
        btn.addEventListener("keydown", event => {
            const buttons = Array.from(modalTabBtns);
            const currentIndex = buttons.indexOf(btn);
            let nextIndex = null;
            if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % buttons.length;
            if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + buttons.length) % buttons.length;
            if (event.key === "Home") nextIndex = 0;
            if (event.key === "End") nextIndex = buttons.length - 1;
            if (nextIndex === null) return;
            event.preventDefault();
            buttons[nextIndex].click();
            buttons[nextIndex].focus();
        });
    });
}

// Show/Hide Helpers
function showLoading(title, subtitle = "Please wait while CareerTrellis prepares your request.", operation = null) {
    loadingTitle.innerText = title;
    loadingSubtitle.classList.remove("search-progress-status", "tailor-progress-status");
    loadingSubtitle.innerText = subtitle;
    activeLoadingOperation = operation;
    loadingActions.hidden = !operation;
    stopLoadingBtn.disabled = false;
    stopLoadingBtn.replaceChildren(
        createElement("i", "fa-solid fa-stop"),
        document.createTextNode(` ${t("common.stop")}`)
    );
    openAccessibleModal(loadingModal, operation ? stopLoadingBtn : loadingTitle);
}

function hideLoading() {
    if (activeLoadingOperation?.kind === "tailor") {
        stopTailorStatusPolling(activeLoadingOperation);
    }
    closeAccessibleModal(loadingModal);
    loadingActions.hidden = true;
    activeLoadingOperation = null;
}

function showCancellableLoading(title, subtitle, options = {}) {
    const operation = {
        id: crypto.randomUUID(),
        stopRequested: false,
        ...options
    };
    showLoading(title, subtitle, operation);
    return operation;
}

function operationHeaders(operation, headers = {}) {
    return { ...headers, "X-CareerTrellis-Operation": operation.id };
}

async function stopActiveLoadingOperation() {
    const operation = activeLoadingOperation;
    if (!operation || operation.stopRequested) return;
    operation.stopRequested = true;
    stopLoadingBtn.disabled = true;
    stopLoadingBtn.replaceChildren(
        createElement("i", "fa-solid fa-spinner fa-spin"),
        document.createTextNode(` ${t("common.stopping")}`)
    );
    loadingTitle.innerText = t("common.stopping");
    loadingSubtitle.classList.remove("search-progress-status", "tailor-progress-status");
    loadingSubtitle.innerText = t("common.stopping.subtitle");
    if (operation.enqueuePending) return;
    await sendStopRequest(operation);
}

async function sendStopRequest(operation) {
    if (activeLoadingOperation !== operation || operation.stopRequestSent) return;
    operation.stopRequestSent = true;
    try {
        const cancelUrl = operation.cancelUrl
            || `${API_URL}/api/operations/${operation.id}/cancel`;
        const response = await fetch(cancelUrl, { method: "POST" });
        const result = await response.json();
        if (activeLoadingOperation !== operation) return;
        if (!response.ok) throw new Error(result.detail || "The stop request could not be sent.");
        if (!result.active && activeLoadingOperation === operation) {
            loadingSubtitle.classList.remove("search-progress-status", "tailor-progress-status");
            if (operation.kind === "tailor") {
                operation.stopRequested = false;
                operation.stopRequestSent = false;
                operation.stopWhenActive = true;
                loadingSubtitle.innerText = "Waiting for tailoring to become active so it can be stopped safely...";
            } else {
                loadingSubtitle.innerText = "The operation has already finished. Finalizing the result...";
            }
        }
    } catch (error) {
        if (activeLoadingOperation !== operation) return;
        operation.stopRequested = false;
        operation.stopRequestSent = false;
        stopLoadingBtn.disabled = false;
        stopLoadingBtn.replaceChildren(
            createElement("i", "fa-solid fa-stop"),
            document.createTextNode(` ${t("common.stop")}`)
        );
        loadingTitle.innerText = t("common.working");
        loadingSubtitle.classList.remove("search-progress-status", "tailor-progress-status");
        loadingSubtitle.innerText = error.message || "The stop request could not be sent.";
    }
}

function showFullBackupModal() {
    fullBackupForm.reset();
    openAccessibleModal(fullBackupModal, fullBackupPassword);
}

function hideFullBackupModal() {
    closeAccessibleModal(fullBackupModal);
    fullBackupForm.reset();
}

function showFullRestoreModal() {
    fullRestoreForm.reset();
    openAccessibleModal(fullRestoreModal, fullRestoreFile);
}

function hideFullRestoreModal() {
    closeAccessibleModal(fullRestoreModal);
    fullRestoreForm.reset();
}

function showAccountErasureModal() {
    accountErasureForm.reset();
    accountErasureStatus.hidden = true;
    accountErasureStatus.textContent = "";
    requestAccountErasureBtn.disabled = false;
    openAccessibleModal(accountErasureModal, accountErasureConfirmation);
}

function hideAccountErasureModal() {
    closeAccessibleModal(accountErasureModal);
    accountErasureForm.reset();
    accountErasureStatus.hidden = true;
    accountErasureStatus.textContent = "";
}

async function requestAccountErasure(event) {
    event.preventDefault();
    if (accountErasureConfirmation.value !== "DELETE MY CAREERTRELLIS DATA") {
        alert("Type the confirmation phrase exactly as shown.");
        accountErasureConfirmation.focus();
        return;
    }
    if (!accountErasureAcknowledgement.checked) {
        alert("Confirm that you understand this request is irreversible.");
        accountErasureAcknowledgement.focus();
        return;
    }
    if (!confirm("Final confirmation: disable this workspace now and permanently erase its CareerTrellis data?")) return;

    requestAccountErasureBtn.disabled = true;
    accountErasureStatus.hidden = false;
    accountErasureStatus.textContent = "Submitting the irreversible erasure request...";
    try {
        const response = await fetch(`${API_URL}/api/account/erasure`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                confirmation: accountErasureConfirmation.value,
                acknowledge_irreversible: true
            })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "The erasure request could not be accepted.");

        document.querySelector(".app-container")?.setAttribute("inert", "");
        accountErasureConfirmation.disabled = true;
        accountErasureAcknowledgement.disabled = true;
        document.getElementById("cancel-account-erasure-btn").hidden = true;
        document.getElementById("close-account-erasure-modal").hidden = true;
        accountErasureStatus.textContent = "Request accepted. This CareerTrellis session has ended, deletion will continue asynchronously, and the request cannot be cancelled. You may close this tab.";
    } catch (error) {
        requestAccountErasureBtn.disabled = false;
        accountErasureStatus.textContent = error.message || "The erasure request could not be accepted.";
    }
}

async function backupResponseMessage(response, fallback) {
    try {
        const payload = await response.json();
        return payload.detail || payload.message || fallback;
    } catch {
        return fallback;
    }
}

async function createFullBackup(event) {
    event.preventDefault();
    const password = fullBackupPassword.value;
    if (password.length < 12) {
        alert("Use at least 12 characters for the backup password.");
        fullBackupPassword.focus();
        return;
    }
    if (password !== fullBackupConfirmPassword.value) {
        alert("The backup passwords do not match.");
        fullBackupConfirmPassword.focus();
        return;
    }

    const operation = showCancellableLoading(
        "Creating Encrypted Backup...",
        "Snapshotting the database, collecting generated materials, and encrypting the complete archive."
    );
    try {
        const response = await fetch(`${API_URL}/api/full-backup`, {
            method: "POST",
            headers: operationHeaders(operation, { "Content-Type": "application/json" }),
            body: JSON.stringify({ password })
        });
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
            const result = await response.json();
            if (result.cancelled) {
                hideLoading();
                alert(result.message || "Backup stopped before a download was created.");
                return;
            }
            throw new Error(result.detail || result.message || "Could not create the encrypted backup.");
        }
        if (!response.ok) {
            throw new Error(await backupResponseMessage(response, "Could not create the encrypted backup."));
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `career-trellis-full-backup-${todayIsoDate()}.ctbackup`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 0);
        const warningCount = Number(response.headers.get("X-CareerTrellis-Backup-Warnings") || 0);
        hideLoading();
        hideFullBackupModal();
        alert(warningCount
            ? `Encrypted backup downloaded. ${warningCount} stale generated-file reference(s) were omitted from the portable snapshot.`
            : "Encrypted full backup downloaded. Keep the backup and its password in separate safe locations.");
    } catch (error) {
        hideLoading();
        alert(`Backup failed: ${error.message}`);
    }
}

async function restoreFullBackup(event) {
    event.preventDefault();
    const file = fullRestoreFile.files && fullRestoreFile.files[0];
    if (!file) {
        alert("Choose a CareerTrellis .ctbackup file.");
        return;
    }
    if (!fullRestoreConfirmReplace.checked) {
        alert("Confirm that the current workspace will be replaced after validation.");
        fullRestoreConfirmReplace.focus();
        return;
    }
    const formData = new FormData();
    formData.append("file", file, file.name);
    formData.append("password", fullRestorePassword.value);
    formData.append("confirm_replace", "true");
    const operation = showCancellableLoading(
        "Validating Encrypted Backup...",
        "Authenticating every file and checking compatibility before the current workspace changes."
    );
    try {
        const response = await fetch(`${API_URL}/api/full-backup/restore`, {
            method: "POST",
            headers: operationHeaders(operation),
            body: formData
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not restore the encrypted backup.");
        if (result.cancelled) {
            hideLoading();
            alert(result.message || "Restore stopped before the current workspace was replaced.");
            return;
        }
        hideLoading();
        hideFullRestoreModal();
        alert(`${result.message}\n\nRecovery folder: data/restore-recovery/${result.recovery_folder}`);
        window.location.reload();
    } catch (error) {
        hideLoading();
        alert(`Restore failed: ${error.message}`);
    }
}

function showTailorModal(resumeMarkdown, coverLetterText, jobId) {
    tailoredResumeDisplay.value = resumeMarkdown;
    coverLetterDisplay.value = coverLetterText;
    tailoredResumeSnapshot = tailoredResumeDisplay.value;
    coverLetterSnapshot = coverLetterDisplay.value;
    clearMaterialsActionStatus();
    downloadResumeBtn.href = `${API_URL}/api/jobs/${jobId}/materials/resume`;
    downloadResumeDocxBtn.href = `${API_URL}/api/jobs/${jobId}/materials/resume.docx`;
    downloadCoverLetterBtn.href = `${API_URL}/api/jobs/${jobId}/materials/cover-letter`;
    downloadCoverLetterPdfBtn.href = `${API_URL}/api/jobs/${jobId}/materials/cover-letter.pdf`;
    openManualApplicationBtn.href = `${API_URL}/api/jobs/${jobId}/apply-manually`;
    const job = currentJobs.get(Number(jobId));
    markAppliedFromMaterialsBtn.hidden = !job
        || !["matched", "tailored", "form_filled", "submitted"].includes(job.status);
    openAccessibleModal(tailorModal, tailoredResumeDisplay);
}

function hideTailorModal() {
    closeAccessibleModal(tailorModal);
    clearMaterialsActionStatus();
}

function hasUnsavedMaterialEdits() {
    return tailoredResumeDisplay.value !== tailoredResumeSnapshot
        || coverLetterDisplay.value !== coverLetterSnapshot;
}

function clearMaterialsActionStatus() {
    materialsActionStatus.textContent = "";
    materialsActionStatus.hidden = true;
}

function showMaterialsActionStatus(message) {
    materialsActionStatus.textContent = String(message);
    materialsActionStatus.hidden = false;
    window.setTimeout(() => materialsActionStatus.focus({ preventScroll: true }), 0);
}

function hideCleanupModal() {
    closeAccessibleModal(cleanupModal);
    cleanupActionsReady = false;
    if (cleanupActionEnableTimer) clearTimeout(cleanupActionEnableTimer);
}

function showJobImportMessage(message, isWarning = false) {
    jobImportMessage.replaceChildren(createElement("strong", "", isWarning ? "Review needed" : "Preview ready"));
    jobImportMessage.appendChild(createElement("p", "margin-top-sm", message));
    jobImportMessage.hidden = false;
}

const JOB_IMPORT_FIELD_LABELS = Object.freeze({
    url: "Job posting URL",
    company: "Company",
    title: "Position",
    location: "Location",
    compensation: "Compensation",
    work_arrangement: "Work arrangement",
    employment_type: "Employment type",
    description: "Job description"
});

function jobImportErrorMessage(detail, fallback) {
    if (typeof detail === "string" && detail.trim()) return detail.trim();
    const entries = Array.isArray(detail) ? detail : [detail];
    const messages = entries.map(entry => {
        if (typeof entry === "string") return entry.trim();
        if (!entry || typeof entry !== "object") return "";
        if (typeof entry.message === "string" && entry.message.trim()) return entry.message.trim();
        if (typeof entry.msg !== "string" || !entry.msg.trim()) return "";
        const location = Array.isArray(entry.loc) ? entry.loc : [];
        const field = [...location].reverse().find(part => (
            typeof part === "string" && part !== "body"
        ));
        const label = JOB_IMPORT_FIELD_LABELS[field] || "Posting details";
        const message = entry.msg.trim().replace(/^Value error,\s*/i, "").replace(/[.]+$/, "");
        return `${label}: ${message}.`;
    }).filter(Boolean);
    return messages.length
        ? `Please correct the following before saving: ${messages.join(" ")}`
        : fallback;
}

function showJobImportModal() {
    jobImportForm.reset();
    jobImportCanonicalUrl = null;
    jobImportFields.hidden = true;
    jobImportMessage.hidden = true;
    saveJobImportBtn.disabled = true;
    openAccessibleModal(jobImportModal, jobImportUrl);
}

function hideJobImportModal() {
    closeAccessibleModal(jobImportModal);
    jobImportCanonicalUrl = null;
}

function invalidateJobImportPreview() {
    if (!jobImportCanonicalUrl) return;
    jobImportCanonicalUrl = null;
    jobImportFields.hidden = true;
    jobImportMessage.hidden = true;
    saveJobImportBtn.disabled = true;
}

async function previewJobImport() {
    const url = jobImportUrl.value.trim();
    if (!url) {
        jobImportUrl.reportValidity();
        return;
    }
    const operation = showCancellableLoading("Previewing Job Posting...", "Validating the public URL and extracting available job details.");
    try {
        const response = await fetch(`${API_URL}/api/jobs/import/preview`, {
            method: "POST",
            headers: operationHeaders(operation, { "Content-Type": "application/json" }),
            body: JSON.stringify({ url })
        });
        let result;
        try {
            result = await response.json();
        } catch {
            throw new Error("Could not preview this posting.");
        }
        hideLoading();
        if (!response.ok) {
            throw new Error(jobImportErrorMessage(result.detail, "Could not preview this posting."));
        }
        if (result.cancelled) {
            showJobImportMessage(result.message || "Preview stopped.", true);
            return;
        }
        if (result.duplicate) {
            const existing = result.existing_job || {};
            jobImportCanonicalUrl = null;
            jobImportFields.hidden = true;
            saveJobImportBtn.disabled = true;
            showJobImportMessage(`This URL is already saved as job #${existing.id}: ${existing.company || "Unknown company"} — ${existing.title || "Untitled role"}.`, true);
            return;
        }
        if (result.suppressed) {
            jobImportCanonicalUrl = null;
            jobImportFields.hidden = true;
            saveJobImportBtn.disabled = true;
            showJobImportMessage(result.message, true);
            return;
        }

        const job = result.job || {};
        jobImportCanonicalUrl = job.url;
        jobImportUrl.value = job.url || url;
        jobImportCompany.value = job.company || "";
        jobImportTitle.value = job.title || "";
        jobImportLocation.value = job.location || "";
        jobImportCompensation.value = job.compensation || "";
        jobImportWorkArrangement.value = job.work_arrangement || "";
        jobImportEmploymentType.value = job.employment_type || "";
        jobImportDescription.value = job.description || "";
        jobImportFields.hidden = false;
        saveJobImportBtn.disabled = false;
        showJobImportMessage(result.message, !result.extraction_succeeded);
        const firstMissing = [jobImportCompany, jobImportTitle, jobImportDescription].find(field => !field.value.trim());
        if (firstMissing) firstMissing.focus();
    } catch (error) {
        hideLoading();
        jobImportCanonicalUrl = null;
        jobImportFields.hidden = true;
        saveJobImportBtn.disabled = true;
        showJobImportMessage(error.message, true);
    }
}

async function saveJobImport(event) {
    event.preventDefault();
    if (!jobImportCanonicalUrl || !jobImportForm.reportValidity()) return;
    const operation = showCancellableLoading("Saving Job Posting...", "Saving the reviewed details and analyzing the match when AI is configured.");
    try {
        const response = await fetch(`${API_URL}/api/jobs/import`, {
            method: "POST",
            headers: operationHeaders(operation, { "Content-Type": "application/json" }),
            body: JSON.stringify({
                url: jobImportCanonicalUrl,
                company: jobImportCompany.value.trim(),
                title: jobImportTitle.value.trim(),
                description: jobImportDescription.value.trim(),
                location: jobImportLocation.value.trim(),
                compensation: jobImportCompensation.value.trim(),
                work_arrangement: jobImportWorkArrangement.value,
                employment_type: jobImportEmploymentType.value
            })
        });
        let result;
        try {
            result = await response.json();
        } catch {
            throw new Error("Could not save this posting.");
        }
        if (!response.ok) {
            throw new Error(jobImportErrorMessage(result.detail, "Could not save this posting."));
        }
        hideLoading();
        if (result.cancelled && !result.saved) {
            showJobImportMessage(result.message || "Job import stopped.", true);
            return;
        }
        hideJobImportModal();
        const [viewChange] = await Promise.all([
            loadJobs({ revealJobId: result.job_id }),
            updateDashboardStats()
        ]);
        logActivity("Job Imported", `Saved manually added job #${result.job_id}.`, "success");
        const viewMessage = viewChange ? `\n\n${viewChange}` : "";
        alert(`${result.message}${viewMessage}`);
    } catch (error) {
        hideLoading();
        showJobImportMessage(error.message, true);
    }
}

async function showCleanupPreview() {
    showLoading("Preparing Cleanup Preview...", "Counting only matched jobs with no application history or generated materials.");
    try {
        const res = await fetch(`${API_URL}/api/jobs/cleanup-preview`);
        const result = await res.json();
        if (!res.ok) throw new Error(result.detail || "Could not prepare cleanup preview.");

        cleanupPreview = result;
        document.getElementById("cleanup-definition").innerText = result.definition;
        document.getElementById("cleanup-archive-count").innerText = result.actions.archive.count;
        document.getElementById("cleanup-delete-count").innerText = result.actions.delete.count;
        document.getElementById("cleanup-protected-count").innerText = result.protected_count;
        document.getElementById("cleanup-restore-count").innerText = result.actions.restore.count;
        const dependentDelete = result.actions.delete_with_dependents;
        const dependentDeleteAvailable = dependentDelete?.available === true;
        const dependentDeleteStat = document.getElementById("cleanup-dependent-delete-stat");
        dependentDeleteStat.hidden = !dependentDeleteAvailable;
        deleteDependentBtn.hidden = !dependentDeleteAvailable;
        if (dependentDeleteAvailable) {
            document.getElementById("cleanup-dependent-delete-count").innerText = dependentDelete.count;
        }

        // Keep action buttons inert while the modal opens. This prevents the
        // click that opened the preview from landing on a newly overlaid action.
        cleanupActionsReady = false;
        archiveUntouchedBtn.disabled = true;
        deleteUntouchedBtn.disabled = true;
        deleteDependentBtn.disabled = true;
        restoreArchivedBtn.disabled = true;

        const sampleList = document.getElementById("cleanup-sample-list");
        sampleList.replaceChildren();
        result.sample.forEach(job => {
            const item = document.createElement("li");
            item.textContent = `${job.company || "Unknown company"} - ${job.title || "Untitled role"}`;
            sampleList.appendChild(item);
        });
        document.getElementById("cleanup-sample-container").style.display = result.sample.length ? "block" : "none";

        await loadJobSuppressions();
        hideLoading();
        openAccessibleModal(cleanupModal, document.getElementById("close-cleanup-modal"));
        cleanupActionEnableTimer = setTimeout(() => {
            cleanupActionsReady = true;
            archiveUntouchedBtn.disabled = result.actions.archive.count === 0;
            deleteUntouchedBtn.disabled = result.actions.delete.count === 0;
            deleteDependentBtn.disabled = !dependentDeleteAvailable || dependentDelete.count === 0;
            restoreArchivedBtn.disabled = result.actions.restore.count === 0;
        }, 500);
    } catch (error) {
        hideLoading();
        console.error(error);
        alert(error.message || "Failed to prepare cleanup preview.");
    }
}

async function loadJobSuppressions() {
    const response = await fetch(`${API_URL}/api/job-suppressions`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Could not load suppressed postings.");

    suppressionCount.textContent = String(result.count || 0);
    suppressionList.replaceChildren();
    suppressionEmpty.hidden = result.items.length > 0;
    clearAllSuppressionsBtn.disabled = result.count === 0;
    result.items.forEach(item => {
        const row = createElement("li", "suppression-item");
        const details = createElement("div");
        details.appendChild(createElement("strong", "", `${item.company || "Unknown company"} — ${item.title || "Untitled role"}`));
        const source = item.deletion_source === "bulk_cleanup" ? "bulk cleanup" : "manual deletion";
        details.appendChild(createElement("span", "", `${item.hostname} · ${item.deleted_at} · ${source}`));
        const clearButton = createActionButton("Allow again", "fa-solid fa-rotate-left", "btn btn-secondary btn-sm", () => clearJobSuppression(item.id));
        row.append(details, clearButton);
        suppressionList.appendChild(row);
    });
}

async function clearJobSuppression(suppressionId) {
    const response = await fetch(`${API_URL}/api/job-suppressions/${suppressionId}`, { method: "DELETE" });
    const result = await response.json();
    if (!response.ok) {
        alert(result.detail || "Could not clear the posting suppression.");
        return;
    }
    await loadJobSuppressions();
}

async function clearAllJobSuppressions() {
    if (!confirm("Allow all previously deleted postings to appear in future searches again?")) return;
    const response = await fetch(`${API_URL}/api/job-suppressions`, { method: "DELETE" });
    const result = await response.json();
    if (!response.ok) {
        alert(result.detail || "Could not clear posting suppressions.");
        return;
    }
    await loadJobSuppressions();
}

async function runCleanupAction(action) {
    if (!cleanupPreview || !cleanupActionsReady) return;
    const preview = cleanupPreview.actions[action];
    if (!preview || preview.count === 0) return;

    const labels = {
        archive: "archive",
        delete: "permanently delete",
        restore: "restore",
        delete_with_dependents: "permanently delete"
    };
    const scope = action === "delete_with_dependents"
        ? "job(s) with saved application work"
        : "untouched job(s)";
    if (!confirm(`This will ${labels[action]} exactly ${preview.count} ${scope}. Continue?`)) return;
    if (action === "delete_with_dependents" && !confirm("This also deletes application records, lifecycle history, engagements, and unshared generated materials for the previewed jobs. Continue?")) return;
    if (action.startsWith("delete") && !confirm("Final confirmation: permanent deletion cannot be undone. Delete the previewed records?")) return;

    hideCleanupModal();
    showLoading(`${labels[action][0].toUpperCase()}${labels[action].slice(1)} Jobs...`, "Applying the previously previewed candidate set in one transaction.");
    try {
        const res = await fetch(`${API_URL}/api/jobs/cleanup`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, preview_token: preview.preview_token })
        });
        const result = await res.json();
        if (!res.ok) throw new Error(result.detail || "Cleanup failed.");

        hideLoading();
        cleanupPreview = null;
        logActivity("Job Cleanup Complete", result.message, action.startsWith("delete") ? "warning" : "success");
        await loadJobs();
        await loadLogs();
        await updateDashboardStats();
        alert(result.message);
    } catch (error) {
        hideLoading();
        console.error(error);
        alert(`${error.message}\n\nRefresh the cleanup preview before trying again.`);
    }
}

// Log Feed Update Helper
function logActivity(title, desc, type = "info") {
    const timeline = document.getElementById("activity-timeline");
    const icons = {
        info: "fa-solid fa-info-circle",
        success: "fa-solid fa-circle-check",
        warning: "fa-solid fa-circle-exclamation",
        error: "fa-solid fa-circle-xmark",
        magic: "fa-solid fa-wand-magic-sparkles",
        rocket: "fa-solid fa-rocket"
    };
    
    const item = document.createElement("div");
    item.className = "timeline-item";
    const icon = createElement("div", "timeline-icon");
    if (type === "success") icon.style.cssText = "border-color: var(--color-green); color: var(--color-green);";
    if (type === "error") icon.style.cssText = "border-color: var(--color-red); color: var(--color-red);";
    icon.appendChild(createElement("i", icons[type] || icons.info));
    const content = createElement("div", "timeline-content");
    content.appendChild(createElement("p", "timeline-title", String(title)));
    content.appendChild(createElement("p", "timeline-desc", String(desc)));
    content.appendChild(createElement("span", "timeline-time", new Date().toLocaleTimeString()));
    item.append(icon, content);
    
    timeline.insertBefore(item, timeline.firstChild);
}

// Fetch & Update API Key status indicator
function setupCredentialManagementLinks() {
    document.querySelectorAll("[data-credential-provider]").forEach(link => {
        const provider = link.dataset.credentialProvider;
        const metadata = PROVIDER_CREDENTIAL_LINKS[provider];
        if (!metadata) {
            link.removeAttribute("href");
            link.hidden = true;
            return;
        }

        const destination = new URL(metadata.url);
        if (destination.protocol !== "https:" || destination.username || destination.password) {
            link.removeAttribute("href");
            link.hidden = true;
            return;
        }

        link.href = destination.href;
        link.textContent = metadata.label;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.referrerPolicy = "no-referrer";
        link.setAttribute("aria-label", `${metadata.label} (opens in a new tab)`);
        link.hidden = false;
    });
}

function selectedAIProvider() {
    return pAiProvider?.value || "";
}

function selectedAIProviderMeta() {
    return AI_PROVIDERS[selectedAIProvider()] || { label: "Unsupported AI provider", defaultModel: "" };
}

function selectedAIProviderAvailable() {
    return Object.hasOwn(AI_PROVIDERS, selectedAIProvider())
        && (selectedAIProvider() !== "anthropic" || anthropicAvailable);
}

function selectedAIKeyConfigured() {
    if (!selectedAIProviderAvailable()) return false;
    if (selectedAIProvider() === "anthropic") return anthropicAvailable && anthropicKeyConfigured;
    return selectedAIProvider() === "openai" ? openAIKeyConfigured : geminiKeyConfigured;
}

function handleAIProviderChange() {
    const knownDefaults = new Set(Object.values(AI_PROVIDERS).map(provider => provider.defaultModel));
    if (selectedAIProvider() === "anthropic" || !pAiModel.value.trim() || knownDefaults.has(pAiModel.value.trim())) {
        pAiModel.value = selectedAIProviderMeta().defaultModel;
    }
    markAIProviderSettingsDirty();
    updateSecretStatuses();
}

function markAIProviderSettingsDirty() {
    aiProviderSettingsSaved = false;
    updateProviderTestAvailability();
}

function selectedAIKeyPending() {
    if (selectedAIProvider() === "anthropic") return !!pAnthropicApiKey?.value.trim();
    const input = selectedAIProvider() === "openai" ? pOpenAIApiKey : pApiKey;
    return !!input?.value.trim();
}

function selectedMapsProvider() {
    return MAPS_PROVIDERS[pMapsProvider?.value] ? pMapsProvider.value : "openstreetmap";
}

function selectedMapsProviderMeta() {
    return MAPS_PROVIDERS[selectedMapsProvider()];
}

function handleMapsProviderChange() {
    markMapsProviderSettingsDirty();
    updateMapsProviderControls();
}

function markMapsProviderSettingsDirty() {
    mapsProviderSettingsSaved = false;
    updateMapsProviderTestAvailability();
}

function selectedMapsKeyPending() {
    return selectedMapsProvider() === "google" && !!pGoogleApiKey?.value.trim();
}

function handleProviderSecretInput() {
    updateSecretSaveAvailability();
    updateProviderTestAvailability();
    updateMapsProviderTestAvailability();
}

function updateSecretSaveAvailability() {
    if (!saveProviderSecretsBtn) return;
    saveProviderSecretsBtn.disabled = ![pApiKey, pOpenAIApiKey, pAnthropicApiKey, pGoogleApiKey]
        .some(input => !input?.disabled && input?.value.trim());
}

function updateMapsProviderControls() {
    const isGoogle = selectedMapsProvider() === "google";
    if (googleMapsKeyGroup) googleMapsKeyGroup.hidden = !isGoogle;
    if (openStreetMapPolicy) openStreetMapPolicy.hidden = isGoogle;
    updateMapsProviderTestAvailability();
}

function updateMapsProviderTestAvailability() {
    if (!testMapsProviderBtn || !mapsProviderTestStatus) return;
    const provider = selectedMapsProviderMeta();
    const hasCredential = !provider.requiresKey || googleMapsKeyConfigured;
    const keyPending = selectedMapsKeyPending();
    testMapsProviderBtn.disabled = !mapsProviderSettingsSaved || !hasCredential || keyPending;
    mapsProviderTestStatus.className = "form-help full-width provider-test-status";
    if (!mapsProviderSettingsSaved) {
        mapsProviderTestStatus.textContent = "Save maps-provider changes before testing.";
    } else if (keyPending) {
        mapsProviderTestStatus.textContent = "Save the Google Places API key change before testing.";
    } else if (!hasCredential) {
        mapsProviderTestStatus.textContent = "Save a Google Places API key before testing.";
    } else if (selectedMapsProvider() === "openstreetmap") {
        mapsProviderTestStatus.textContent = "Ready for a rate-limited OpenStreetMap test lookup (© OpenStreetMap contributors).";
    } else {
        mapsProviderTestStatus.textContent = `Ready to test the saved ${provider.label} configuration.`;
    }
}

function updateProviderTestAvailability() {
    if (!testAIProviderBtn || !aiProviderTestStatus) return;
    const provider = selectedAIProviderMeta();
    const hasKey = selectedAIKeyConfigured();
    const keyPending = selectedAIKeyPending();
    const unavailable = !selectedAIProviderAvailable();
    testAIProviderBtn.disabled = aiProviderTestRunning || unavailable || !aiProviderSettingsSaved || !hasKey || keyPending;
    if (aiProviderTestRunning) return;
    aiProviderTestStatus.className = "form-help full-width provider-test-status";
    if (unavailable) {
        aiProviderTestStatus.textContent = selectedAIProvider() === "anthropic"
            ? "Claude is currently unavailable here. Encrypted key support is required; your saved selection and key are preserved."
            : "The saved AI provider is unsupported. Select an available provider and save your settings.";
    } else if (!aiProviderSettingsSaved) {
        aiProviderTestStatus.textContent = "Save AI provider and model changes before testing.";
    } else if (keyPending) {
        aiProviderTestStatus.textContent = `Save the ${provider.label} API key change before testing.`;
    } else if (!hasKey) {
        aiProviderTestStatus.textContent = `Save a ${provider.label} API key before testing.`;
    } else {
        aiProviderTestStatus.textContent = `Ready to test the saved ${provider.label} model and key. This request may charge your provider account.`;
    }
}

function updateApiKeyStatus() {
    const indicator = apiStatusBadge.querySelector(".status-indicator");
    const text = apiStatusBadge.querySelector(".status-text");
    const provider = selectedAIProviderMeta();
    const hasKey = selectedAIKeyConfigured();
    
    if (hasKey) {
        indicator.className = "status-indicator green";
        text.innerText = `${provider.label} Key Saved`;
    } else {
        indicator.className = "status-indicator red";
        text.innerText = `${provider.label} Key Missing`;
    }
}

function updateSecretFieldStatus(input, status, help, configured, providerName, configuredHelp, missingHelp) {
    input.placeholder = configured ? "Saved — enter a new key to replace" : `Enter ${providerName} API key`;
    status.className = `secret-key-status ${configured ? "configured" : "missing"}`;
    status.textContent = configured ? "Saved" : "Not saved";
    help.textContent = configured ? configuredHelp : missingHelp;
}

function updateSecretStatuses() {
    const claudeOption = pAiProvider.querySelector('option[value="anthropic"]');
    if (claudeOption) claudeOption.disabled = !anthropicAvailable;
    pAnthropicApiKey.disabled = !anthropicAvailable;
    toggleAnthropicApiVisibilityBtn.disabled = !anthropicAvailable;
    pAiModel.readOnly = selectedAIProvider() === "anthropic";
    const modelSuggestions = document.getElementById("ai-model-suggestions");
    modelSuggestions.replaceChildren();
    if (selectedAIProviderAvailable()) {
        const option = document.createElement("option");
        option.value = selectedAIProviderMeta().defaultModel;
        modelSuggestions.appendChild(option);
    }
    document.getElementById("ai-model-capability-help").textContent = selectedAIProvider() === "anthropic"
        ? "Claude uses the fixed model shown above. The test checks structured output; scanned-PDF OCR needs separate image support and consent."
        : "Suggestions apply to the selected provider and do not guarantee access for your API account. Custom models must support structured output; scanned-PDF OCR also needs image support. The test checks structured output only.";
    document.getElementById("save-profile-btn").disabled = !selectedAIProviderAvailable();
    anthropicAvailabilityHelp.textContent = anthropicAvailable
        ? "Claude uses Claude Sonnet 5.5. Save your Claude API key below, then save these settings."
        : "Claude is currently unavailable here. Encrypted key support is required; your saved selection and key are preserved.";
    updateSecretFieldStatus(
        pAnthropicApiKey, pAnthropicKeyStatus, pAnthropicKeyHelp, anthropicKeyConfigured, "Claude",
        "Saved securely. The key is never returned to your browser; leave this field blank to keep it or enter a replacement.",
        "Required when Anthropic Claude is selected. A saved key is never returned to your browser.",
    );
    if (!anthropicAvailable) {
        pAnthropicKeyStatus.className = "secret-key-status unavailable";
        pAnthropicKeyStatus.textContent = "Unavailable here";
        pAnthropicKeyHelp.textContent = "Claude key changes are unavailable until encrypted key support is ready. Any saved key is preserved.";
    }
    updateSecretFieldStatus(
        pApiKey,
        pGeminiKeyStatus,
        pGeminiKeyHelp,
        geminiKeyConfigured,
        "Gemini",
        "Saved securely. The key is never returned to your browser; leave this field blank to keep it or enter a replacement.",
        "Required when Google Gemini is selected. A saved key is never returned to your browser.",
    );
    updateSecretFieldStatus(
        pOpenAIApiKey,
        pOpenAIKeyStatus,
        pOpenAIKeyHelp,
        openAIKeyConfigured,
        "OpenAI",
        "Saved securely. The key is never returned to your browser; leave this field blank to keep it or enter a replacement.",
        "Required when OpenAI is selected. A saved key is never returned to your browser.",
    );
    updateSecretFieldStatus(
        pGoogleApiKey,
        pGoogleKeyStatus,
        pGoogleKeyHelp,
        googleMapsKeyConfigured,
        "Google Places",
        "Saved securely. The key is never returned to your browser; leave this field blank to keep it or enter a replacement.",
        "Required when Google Places is selected. A saved key is never returned to your browser.",
    );
    updateApiKeyStatus();
    updateSecretSaveAvailability();
    updateProviderTestAvailability();
    updateMapsProviderControls();
}

function markSecretStatusesUnavailable() {
    anthropicAvailable = false;
    pAnthropicApiKey.disabled = true;
    toggleAnthropicApiVisibilityBtn.disabled = true;
    const claudeOption = pAiProvider.querySelector('option[value="anthropic"]');
    if (claudeOption) claudeOption.disabled = true;
    anthropicAvailabilityHelp.textContent = "Claude availability could not be checked. Reload the page to try again.";
    if (!selectedAIProviderAvailable()) document.getElementById("save-profile-btn").disabled = true;
    updateSecretSaveAvailability();
    updateProviderTestAvailability();
    [pGeminiKeyStatus, pOpenAIKeyStatus, pAnthropicKeyStatus, pGoogleKeyStatus].forEach(status => {
        status.className = "secret-key-status unavailable";
        status.textContent = "Status unavailable";
    });
}

function updateStartupActivity(profile) {
    const title = document.getElementById("startup-activity-title");
    const description = document.getElementById("startup-activity-description");
    if (!title || !description) return;

    const profileReady = !!(profile?.name && profile?.email && profile?.base_resume_text);
    const provider = selectedAIProviderMeta();
    if (profileReady) {
        title.textContent = t("profile.loaded");
        description.textContent = selectedAIKeyConfigured()
            ? t("profile.loaded.ready")
            : t("profile.loaded.key", { provider: provider.label });
    } else {
        title.textContent = t("profile.setup");
        description.textContent = t("profile.setup.help");
    }
}

// ----------------------------------------------------
// API Communication Logic
// ----------------------------------------------------

// Load Candidate Profile
async function loadProfile() {
    try {
        const res = await fetch(`${API_URL}/api/profile`);
        if (!res.ok) throw new Error(`Profile API returned HTTP ${res.status}`);
        const profile = await res.json();
        
        if (profile) {
            loadedProfile = profile;
            setInterfaceLanguage(profile.interface_language || "en");
            pName.value = profile.name || "";
            pEmail.value = profile.email || "";
            pPhone.value = profile.phone || "";
            pGithub.value = profile.github || "";
            pLinkedin.value = profile.linkedin || "";
            pWebsite.value = profile.website || "";
            const savedProvider = profile.ai_provider ?? "gemini";
            if (!Object.hasOwn(AI_PROVIDERS, savedProvider)) {
                const unavailableOption = document.createElement("option");
                unavailableOption.value = savedProvider;
                unavailableOption.textContent = "Unsupported saved AI provider";
                unavailableOption.disabled = true;
                pAiProvider.appendChild(unavailableOption);
            }
            pAiProvider.value = savedProvider;
            pAiModel.value = profile.ai_model || selectedAIProviderMeta().defaultModel;
            pApiKey.value = "";
            pOpenAIApiKey.value = "";
            pAnthropicApiKey.value = "";
            pAnthropicApiKey.type = "password";
            toggleAnthropicApiVisibilityBtn.setAttribute("aria-label", "Show Claude API key");
            toggleAnthropicApiVisibilityBtn.querySelector("i").className = "fa-solid fa-eye";
            pMapsProvider.value = profile.maps_provider || "openstreetmap";
            pGoogleApiKey.value = "";
            geminiKeyConfigured = !!profile.gemini_api_key_configured;
            openAIKeyConfigured = !!profile.openai_api_key_configured;
            anthropicKeyConfigured = !!profile.anthropic_api_key_configured;
            anthropicAvailable = profile.anthropic_available === true;
            googleMapsKeyConfigured = !!profile.google_maps_api_key_configured;
            aiProviderSettingsSaved = true;
            mapsProviderSettingsSaved = true;
            updateSecretStatuses();
            updateStartupActivity(profile);
            pResume.value = profile.base_resume_text || "";
            pResumeMode.value = profile.resume_mode || "general_professional";
            pResumeName.value = "Primary Resume";
            pPreferUsHeadquarters.checked = profile.prefer_us_headquarters !== 0;
            await loadBaseResumeLibrary(profile.active_base_resume_id);
            
            userDisplayName.innerText = profile.name || t("common.candidate");
            // Sync dashboard statistics
            updateDashboardStats();
        }
    } catch (e) {
        console.error("Failed to load profile", e);
        const indicator = apiStatusBadge?.querySelector(".status-indicator");
        const statusText = apiStatusBadge?.querySelector(".status-text");
        if (indicator) indicator.className = "status-indicator red";
        if (statusText) statusText.innerText = t("profile.api_unavailable");
        markSecretStatusesUnavailable();
        logActivity("Error Loading Profile", "Could not fetch profile settings from database.", "error");
    }
}

function readProfessionalEvidence() {
    return Object.fromEntries(
        Object.entries(professionalEvidenceFields).map(([field, control]) => [field, control?.value.trim() || ""])
    );
}

function setProfessionalEvidence(evidence = {}) {
    Object.entries(professionalEvidenceFields).forEach(([field, control]) => {
        if (control) control.value = evidence?.[field] || "";
    });
    updateProfessionalEvidenceSummary();
}

function updateProfessionalEvidenceSummary() {
    const count = Object.values(readProfessionalEvidence()).filter(Boolean).length;
    if (professionalEvidenceCount) {
        professionalEvidenceCount.hidden = count === 0;
        professionalEvidenceCount.textContent = `${count} section${count === 1 ? "" : "s"}`;
    }
    if (evidenceModeGuidance) {
        evidenceModeGuidance.textContent = i18n.getLanguage() === "en"
            ? (RESUME_EVIDENCE_GUIDANCE[pResumeMode?.value] || RESUME_EVIDENCE_GUIDANCE.general_professional)
            : t("profile.evidence.help");
    }
    professionalEvidenceEditor?.classList.toggle("has-evidence", count > 0);
    updateBaseResumeActions();
}

async function saveProviderSecrets(e) {
    e.preventDefault();
    const secretPayload = {};
    if (pApiKey.value.trim()) secretPayload.gemini_api_key = pApiKey.value.trim();
    if (pOpenAIApiKey.value.trim()) secretPayload.openai_api_key = pOpenAIApiKey.value.trim();
    if (anthropicAvailable && pAnthropicApiKey.value.trim()) secretPayload.anthropic_api_key = pAnthropicApiKey.value.trim();
    if (pGoogleApiKey.value.trim()) secretPayload.google_maps_api_key = pGoogleApiKey.value.trim();
    if (!Object.keys(secretPayload).length) return;

    saveProviderSecretsBtn.disabled = true;
    providerSecretSaveStatus.className = "form-help provider-secret-save-status";
    providerSecretSaveStatus.textContent = "Saving API keys securely…";

    try {
        const response = await fetch(`${API_URL}/api/profile/secrets`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(secretPayload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not update API keys.");

        geminiKeyConfigured = !!result.gemini_api_key_configured;
        openAIKeyConfigured = !!result.openai_api_key_configured;
        anthropicKeyConfigured = !!result.anthropic_api_key_configured;
        googleMapsKeyConfigured = !!result.google_maps_api_key_configured;
        pApiKey.value = "";
        pOpenAIApiKey.value = "";
        pAnthropicApiKey.value = "";
        pAnthropicApiKey.type = "password";
        toggleAnthropicApiVisibilityBtn.setAttribute("aria-label", "Show Claude API key");
        toggleAnthropicApiVisibilityBtn.querySelector("i").className = "fa-solid fa-eye";
        pGoogleApiKey.value = "";
        updateSecretStatuses();
        updateStartupActivity(loadedProfile);
        providerSecretSaveStatus.className = "form-help provider-secret-save-status success";
        providerSecretSaveStatus.textContent = "API keys saved securely. Entered values were cleared from this page.";
        logActivity("API Keys Saved", "Provider credentials were added or replaced without exposing their values.", "success");
    } catch (err) {
        console.error(err);
        updateSecretSaveAvailability();
        providerSecretSaveStatus.className = "form-help provider-secret-save-status error";
        providerSecretSaveStatus.textContent = err.message || "Could not update API keys.";
        logActivity("API Key Save Failed", "Provider credentials could not be updated.", "error");
    }
}

function professionalEvidencePreview(evidence = {}) {
    const labels = {
        skills: "SKILLS", projects: "PROJECTS", portfolio: "PORTFOLIO LINKS",
        licenses: "PROFESSIONAL LICENSES", certifications: "CERTIFICATIONS",
        work_samples: "WORK SAMPLES"
    };
    const sections = Object.entries(evidence)
        .filter(([, value]) => String(value || "").trim())
        .map(([field, value]) => `${labels[field] || field.toUpperCase()}\n${String(value).trim()}`);
    return sections.join("\n\n");
}

// Save Candidate Profile
async function saveProfile(e) {
    e.preventDefault();
    if (!selectedAIProviderAvailable()) {
        alert("Select an available AI provider before saving your settings.");
        return;
    }
    if (pResume.value.trim() && !pResumeName.value.trim()) {
        alert(t("profile.resume_name.required"));
        pResumeName.focus();
        return;
    }
    showLoading(t("profile.saving.title"), t("profile.saving.subtitle"));
    
    const payload = {
        name: pName.value.trim(),
        email: pEmail.value.trim(),
        phone: pPhone.value.trim(),
        github: pGithub.value.trim(),
        linkedin: pLinkedin.value.trim(),
        website: pWebsite.value.trim(),
        base_resume_id: currentBaseResumeId,
        base_resume_name: pResumeName.value.trim() || "Primary Resume",
        base_resume_text: pResume.value.trim(),
        professional_evidence: readProfessionalEvidence(),
        resume_mode: pResumeMode.value,
        ai_provider: selectedAIProvider(),
        ai_model: pAiModel.value.trim(),
        maps_provider: selectedMapsProvider(),
        prefer_us_headquarters: pPreferUsHeadquarters.checked,
        interface_language: i18n.getLanguage()
    };
    
    try {
        const res = await fetch(`${API_URL}/api/profile`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const result = await res.json();
        if (!res.ok) throw new Error(result.detail || t("profile.save.failed"));
        
        if (result.success) {
            currentBaseResumeId = result.base_resume_id || currentBaseResumeId;
            await loadBaseResumeLibrary(currentBaseResumeId);
            loadedProfile = { ...loadedProfile, ...payload };
            userDisplayName.innerText = payload.name || t("common.candidate");
            aiProviderSettingsSaved = true;
            mapsProviderSettingsSaved = true;
            updateSecretStatuses();
            updateStartupActivity(payload);
            const versionNote = result.base_resume_version_created
                ? ` Resume version ${result.base_resume_version} created.`
                : " Resume content was unchanged; no duplicate version was created.";
            logActivity("Profile Saved", `Contact details and ${selectedAIProviderMeta().label} settings saved.${versionNote}`, "success");
            hideLoading();
            alert(t("profile.save.success"));
        }
    } catch (err) {
        hideLoading();
        console.error(err);
        alert(err.message || t("profile.save.failed"));
        logActivity("Profile Save Failed", "Error storing profile adjustments.", "error");
    }
}

function baseResumeEditorState() {
    return {
        id: currentBaseResumeId,
        name: pResumeName.value.trim(),
        resume_mode: pResumeMode.value,
        content: pResume.value.trim(),
        professional_evidence: readProfessionalEvidence()
    };
}

function rememberBaseResumeSnapshot() {
    baseResumeSnapshot = JSON.stringify(baseResumeEditorState());
}

function baseResumeEditorIsDirty() {
    return baseResumeSnapshot !== null && JSON.stringify(baseResumeEditorState()) !== baseResumeSnapshot;
}

function updateBaseResumeActions() {
    const savedResumeSelected = Number.isInteger(currentBaseResumeId);
    baseResumeHistoryBtn.disabled = !savedResumeSelected;
    deleteBaseResumeBtn.disabled = !savedResumeSelected;
    duplicateBaseResumeBtn.disabled = !pResume.value.trim();
}

async function loadBaseResumeLibrary(preferredId = null) {
    const response = await fetch(`${API_URL}/api/base-resumes`);
    if (!response.ok) throw new Error("Could not load the base resume library.");
    baseResumes = await response.json();
    baseResumeSelect.replaceChildren();
    if (!baseResumes.length) {
        const option = new Option("Unsaved resume", "");
        baseResumeSelect.add(option);
        currentBaseResumeId = null;
        pResumeName.value = pResumeName.value || "Primary Resume";
        setProfessionalEvidence();
        rememberBaseResumeSnapshot();
        updateBaseResumeActions();
        return;
    }

    baseResumes.forEach(resume => {
        const label = `${resume.name} · ${resume.version_count} version${resume.version_count === 1 ? "" : "s"}${resume.active ? " · Active" : ""}`;
        baseResumeSelect.add(new Option(label, String(resume.id)));
    });
    const selected = baseResumes.find(resume => resume.id === Number(preferredId))
        || baseResumes.find(resume => resume.active)
        || baseResumes[0];
    await loadBaseResumeDetails(selected.id, false);
}

async function loadBaseResumeDetails(resumeId, activate = false) {
    if (activate) {
        const activation = await fetch(`${API_URL}/api/base-resumes/${resumeId}/activate`, { method: "POST" });
        const activationResult = await activation.json();
        if (!activation.ok) throw new Error(activationResult.detail || "Could not select the base resume.");
    }
    const response = await fetch(`${API_URL}/api/base-resumes/${resumeId}`);
    const resume = await response.json();
    if (!response.ok) throw new Error(resume.detail || "Could not load the base resume.");
    currentBaseResumeId = Number(resume.id);
    baseResumeSelect.value = String(resume.id);
    pResumeName.value = resume.name;
    pResumeMode.value = resume.resume_mode;
    pResume.value = resume.content;
    setProfessionalEvidence(resume.professional_evidence);
    rememberBaseResumeSnapshot();
    updateBaseResumeActions();
}

async function selectBaseResume() {
    const resumeId = Number(baseResumeSelect.value);
    if (!resumeId || resumeId === currentBaseResumeId) return;
    if (baseResumeEditorIsDirty() && !confirm("Discard unsaved resume edits and select another base resume?")) {
        baseResumeSelect.value = currentBaseResumeId ? String(currentBaseResumeId) : "";
        return;
    }
    try {
        await loadBaseResumeDetails(resumeId, true);
        await loadBaseResumeLibrary(resumeId);
        logActivity("Base Resume Selected", `${pResumeName.value} is now used for tailoring.`, "success");
    } catch (error) {
        alert(error.message);
        baseResumeSelect.value = currentBaseResumeId ? String(currentBaseResumeId) : "";
    }
}

function startNewBaseResume() {
    if (baseResumeEditorIsDirty() && !confirm("Discard unsaved resume edits and start a new base resume?")) return;
    currentBaseResumeId = null;
    baseResumeSelect.value = "";
    if (!baseResumeSelect.querySelector('option[value=""]')) {
        baseResumeSelect.insertBefore(new Option("Unsaved resume", ""), baseResumeSelect.firstChild);
    }
    pResumeName.value = "New Resume";
    pResumeMode.value = "general_professional";
    pResume.value = "";
    setProfessionalEvidence();
    baseResumeSnapshot = "__unsaved_new_resume__";
    updateBaseResumeActions();
    pResumeName.focus();
}

function beginBaseResumeCopy() {
    const sourceName = pResumeName.value.trim() || "Resume";
    currentBaseResumeId = null;
    if (!baseResumeSelect.querySelector('option[value=""]')) {
        baseResumeSelect.insertBefore(new Option("Unsaved copy", ""), baseResumeSelect.firstChild);
    }
    baseResumeSelect.value = "";
    pResumeName.value = `Copy of ${sourceName}`.slice(0, 120);
    baseResumeSnapshot = "__unsaved_resume_copy__";
    updateBaseResumeActions();
    pResumeName.focus();
    pResumeName.select();
}

async function removeBaseResume() {
    if (!currentBaseResumeId) return;
    const unsavedWarning = baseResumeEditorIsDirty() ? " Unsaved edits will also be discarded." : "";
    if (!confirm(`Delete “${pResumeName.value}” and all of its saved versions?${unsavedWarning}`)) return;
    try {
        const response = await fetch(`${API_URL}/api/base-resumes/${currentBaseResumeId}`, { method: "DELETE" });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not delete the base resume.");
        await loadBaseResumeLibrary(result.active_resume?.id || null);
        logActivity("Base Resume Deleted", "The resume and its version history were removed.", "success");
    } catch (error) {
        alert(error.message);
    }
}

async function showBaseResumeHistory() {
    if (!currentBaseResumeId) return;
    try {
        const response = await fetch(`${API_URL}/api/base-resumes/${currentBaseResumeId}/versions`);
        const versions = await response.json();
        if (!response.ok) throw new Error(versions.detail || "Could not load resume history.");
        baseResumeHistorySubtitle.textContent = pResumeName.value;
        baseResumeVersionList.replaceChildren();
        baseResumeVersionPreviewTitle.textContent = "Select a version to preview";
        baseResumeVersionPreviewContent.textContent = "";
        selectedBaseResumeVersion = null;
        restoreBaseResumeVersionBtn.disabled = true;
        versions.forEach(version => {
            const button = createElement("button", "resume-version-item");
            button.type = "button";
            button.appendChild(createElement("strong", "", `Version ${version.version_number} · ${version.name}`));
            const evidenceSummary = version.evidence_section_count
                ? ` · ${version.evidence_section_count} evidence section${version.evidence_section_count === 1 ? "" : "s"}`
                : "";
            button.appendChild(createElement("span", "", `${new Date(version.created_at).toLocaleString()} · ${version.character_count.toLocaleString()} characters${evidenceSummary}`));
            button.addEventListener("click", () => previewBaseResumeVersion(version.version_number, button));
            baseResumeVersionList.appendChild(button);
        });
        openAccessibleModal(baseResumeHistoryModal, () => baseResumeVersionList.querySelector("button"));
    } catch (error) {
        alert(error.message);
    }
}

async function previewBaseResumeVersion(versionNumber, button) {
    const response = await fetch(`${API_URL}/api/base-resumes/${currentBaseResumeId}/versions/${versionNumber}`);
    const version = await response.json();
    if (!response.ok) {
        alert(version.detail || "Could not preview this resume version.");
        return;
    }
    baseResumeVersionList.querySelectorAll(".resume-version-item").forEach(item => item.classList.remove("selected"));
    button.classList.add("selected");
    selectedBaseResumeVersion = versionNumber;
    baseResumeVersionPreviewTitle.textContent = `Version ${versionNumber} · ${version.name}`;
    const evidencePreview = professionalEvidencePreview(version.professional_evidence);
    baseResumeVersionPreviewContent.textContent = evidencePreview
        ? `${version.content}\n\nROLE-SPECIFIC PROFESSIONAL EVIDENCE\n\n${evidencePreview}`
        : version.content;
    restoreBaseResumeVersionBtn.disabled = false;
}

async function restoreSelectedBaseResumeVersion() {
    if (!currentBaseResumeId || !selectedBaseResumeVersion) return;
    const unsavedWarning = baseResumeEditorIsDirty() ? " Unsaved editor changes will be discarded." : "";
    if (!confirm(`Restore version ${selectedBaseResumeVersion}? A new version will preserve this change.${unsavedWarning}`)) return;
    const restoredFromVersion = selectedBaseResumeVersion;
    try {
        const response = await fetch(`${API_URL}/api/base-resumes/${currentBaseResumeId}/versions/${selectedBaseResumeVersion}/restore`, { method: "POST" });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not restore the resume version.");
        hideBaseResumeHistory();
        await loadBaseResumeLibrary(currentBaseResumeId);
        logActivity("Resume Version Restored", `Version ${restoredFromVersion} was restored as version ${result.version_number}.`, "success");
    } catch (error) {
        alert(error.message);
    }
}

function hideBaseResumeHistory() {
    closeAccessibleModal(baseResumeHistoryModal);
    selectedBaseResumeVersion = null;
}

async function testSavedMapsProvider() {
    const provider = selectedMapsProviderMeta();
    const operation = showCancellableLoading(
        `Testing ${provider.label}...`,
        selectedMapsProvider() === "openstreetmap"
            ? "Running one policy-compliant, rate-limited lookup."
            : "Validating the saved Google Places key and lookup capability."
    );
    mapsProviderTestStatus.className = "form-help full-width provider-test-status";
    mapsProviderTestStatus.textContent = `Testing the saved ${provider.label} configuration…`;
    try {
        const response = await fetch(`${API_URL}/api/profile/maps-provider/validate`, {
            method: "POST",
            headers: operationHeaders(operation)
        });
        const result = await response.json();
        hideLoading();
        if (result.cancelled) {
            mapsProviderTestStatus.textContent = result.message || "Maps provider test stopped.";
            return;
        }
        if (!response.ok) throw new Error(result.detail || "The maps provider test failed.");
        mapsProviderTestStatus.className = "form-help full-width provider-test-status success";
        mapsProviderTestStatus.textContent = `${result.message}${result.attribution ? ` ${result.attribution}.` : ""}`;
        logActivity("Maps Provider Ready", result.message, "success");
    } catch (error) {
        hideLoading();
        mapsProviderTestStatus.className = "form-help full-width provider-test-status error";
        mapsProviderTestStatus.textContent = error.message || "The maps provider test failed.";
        logActivity("Maps Provider Test Failed", mapsProviderTestStatus.textContent, "error");
    }
}

async function testSavedAIProvider() {
    if (aiProviderTestRunning || !selectedAIProviderAvailable() || !aiProviderSettingsSaved
        || !selectedAIKeyConfigured() || selectedAIKeyPending()) return;
    aiProviderTestRunning = true;
    const provider = selectedAIProviderMeta();
    const operation = showCancellableLoading(
        `Testing ${provider.label}...`,
        "Validating the saved key, selected model, and structured-output capability."
    );
    // The modal must capture its keyboard opener before disabling it blurs it.
    testAIProviderBtn.disabled = true;
    aiProviderTestStatus.className = "form-help full-width provider-test-status";
    aiProviderTestStatus.textContent = `Testing the saved ${provider.label} configuration…`;
    try {
        const response = await fetch(`${API_URL}/api/profile/ai-provider/validate`, {
            method: "POST",
            headers: operationHeaders(operation)
        });
        const result = await response.json();
        hideLoading();
        if (result.cancelled) {
            aiProviderTestStatus.textContent = result.message || "AI provider test stopped.";
            return;
        }
        if (!response.ok) throw new Error(result.detail || "The AI provider test failed.");
        aiProviderTestStatus.className = "form-help full-width provider-test-status success";
        aiProviderTestStatus.textContent = `${result.message} Model: ${result.model}.`;
        logActivity("AI Provider Ready", `${result.provider_label} model ${result.model} passed capability validation.`, "success");
    } catch (error) {
        hideLoading();
        aiProviderTestStatus.className = "form-help full-width provider-test-status error";
        aiProviderTestStatus.textContent = error.message || "The AI provider test failed.";
        logActivity("AI Provider Test Failed", aiProviderTestStatus.textContent, "error");
    } finally {
        aiProviderTestRunning = false;
        testAIProviderBtn.disabled = !selectedAIProviderAvailable() || !aiProviderSettingsSaved
            || !selectedAIKeyConfigured() || selectedAIKeyPending();
    }
}

// Parse supported resume documents into editable text
async function handleResumeUpload(e) {
    const file = e.target.files[0];
    if (!file) return;
    
    const operation = showCancellableLoading("Parsing Resume File...", `Reading ${file.name}`);
    
    const formData = new FormData();
    formData.append("file", file);
    formData.append("allow_ocr", resumeOcrConsent?.checked ? "true" : "false");
    
    try {
        const res = await fetch(`${API_URL}/api/profile/upload-resume`, {
            method: "POST",
            headers: operationHeaders(operation),
            body: formData
        });
        
        const result = await res.json();
        if (result.cancelled) {
            alert(result.message || "Resume import stopped.");
        } else if (result.success) {
            pResume.value = result.resume_text;
            updateBaseResumeActions();
            const method = result.ocr_used ? " with selected-provider OCR" : " locally";
            logActivity("Resume File Imported", `Imported ${String(result.source_format || "resume").toUpperCase()} text from ${file.name}${method}. Click 'Save Settings' to save.`, "success");
        } else {
            alert(result.detail || "Failed to upload resume file.");
        }
    } catch (err) {
        console.error(err);
        alert("Failed to upload file.");
    } finally {
        hideLoading();
    }
}

// Load Job Search Postings
async function loadJobs(options = {}) {
    try {
        const res = await fetch(`${API_URL}/api/jobs`);
        const jobs = await res.json();
        loadedJobs = jobs || [];
        currentJobs = new Map((jobs || []).map(job => [Number(job.id), job]));
        return renderFilteredJobs(options.revealJobId || null);
    } catch (e) {
        console.error(e);
        logActivity("Error Loading Jobs", "Could not query matched jobs list.", "error");
    }
}

function numericJobFilterValue(control) {
    const value = String(control?.value || "").trim();
    if (!value) return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
}

function currentAdvancedJobFilters() {
    return {
        employment: jobEmploymentFilter?.value || "",
        commute: jobCommuteFilter?.value || "",
        annualCompensation: numericJobFilterValue(jobMinAnnualCompensation),
        hourlyRate: numericJobFilterValue(jobMinHourlyRate),
        shift: jobShiftFilter?.value || "",
        maxTravel: numericJobFilterValue(jobMaxTravelFilter),
        sponsorship: jobSponsorshipFilter?.value || "",
        clearance: numericJobFilterValue(jobClearanceFilter),
        license: jobLicenseFilter?.value || "",
        conditions: jobConditionsFilter?.value || "",
        includeUnknown: jobIncludeUnknown?.checked !== false
    };
}

function knownJobFilterMatch(value, predicate, includeUnknown) {
    if (value === null || value === undefined || value === "" || value === "unknown") {
        return includeUnknown;
    }
    return predicate(value);
}

function jobMatchesAdvancedFilters(job, filters = currentAdvancedJobFilters()) {
    const facets = job.filter_facets || {};
    if (filters.employment && !knownJobFilterMatch(
        facets.employment_type,
        value => value === filters.employment,
        filters.includeUnknown
    )) return false;

    if (filters.commute) {
        const commuteMatches = value => filters.commute === "remote_or_hybrid"
            ? ["remote", "hybrid"].includes(value)
            : value === filters.commute;
        if (!knownJobFilterMatch(facets.commute_requirement, commuteMatches, filters.includeUnknown)) return false;
    }

    if (filters.annualCompensation !== null) {
        const annualMaximum = facets.compensation_period === "annual" ? facets.compensation_max : null;
        if (!knownJobFilterMatch(
            annualMaximum,
            value => Number(value) >= filters.annualCompensation,
            filters.includeUnknown
        )) return false;
    }

    if (filters.hourlyRate !== null) {
        const hourlyMaximum = facets.compensation_period === "hourly" ? facets.compensation_max : null;
        if (!knownJobFilterMatch(
            hourlyMaximum,
            value => Number(value) >= filters.hourlyRate,
            filters.includeUnknown
        )) return false;
    }

    if (filters.shift) {
        const shiftTags = Array.isArray(facets.shift_tags) ? facets.shift_tags : [];
        if (!shiftTags.length) {
            if (!filters.includeUnknown) return false;
        } else if (filters.shift === "day_only"
            && (!shiftTags.includes("day") || shiftTags.some(tag => ["night", "evening", "rotating", "weekend", "on_call"].includes(tag)))) {
            return false;
        } else if (filters.shift === "no_nights" && shiftTags.some(tag => ["night", "rotating"].includes(tag))) {
            return false;
        } else if (filters.shift === "no_on_call" && shiftTags.includes("on_call")) {
            return false;
        }
    }

    if (filters.maxTravel !== null) {
        const travelPercent = facets.travel_required === false ? 0 : facets.travel_percent;
        if (!knownJobFilterMatch(
            travelPercent,
            value => Number(value) <= filters.maxTravel,
            filters.includeUnknown
        )) return false;
    }

    if (filters.sponsorship) {
        const sponsorshipMatches = value => filters.sponsorship === "available"
            ? value === "available"
            : value !== "unavailable";
        if (!knownJobFilterMatch(facets.sponsorship, sponsorshipMatches, filters.includeUnknown)) return false;
    }

    if (filters.clearance !== null && !knownJobFilterMatch(
        facets.clearance_rank,
        value => Number(value) <= filters.clearance,
        filters.includeUnknown
    )) return false;

    if (filters.license === "exclude_required" && facets.license_required === true) return false;
    if (filters.conditions === "exclude_physical" && facets.physical_conditions === true) return false;
    return true;
}

function activeAdvancedJobFilterCount(filters = currentAdvancedJobFilters()) {
    return [
        filters.employment, filters.commute, filters.annualCompensation, filters.hourlyRate,
        filters.shift, filters.maxTravel, filters.sponsorship, filters.clearance,
        filters.license, filters.conditions
    ].filter(value => value !== "" && value !== null && value !== undefined).length;
}

function updateAdvancedJobFilterSummary(filters = currentAdvancedJobFilters()) {
    const count = activeAdvancedJobFilterCount(filters);
    if (jobActiveFilterCount) {
        jobActiveFilterCount.hidden = count === 0;
        jobActiveFilterCount.textContent = `${count} active`;
    }
    advancedJobFilters?.classList.toggle("has-active-filters", count > 0);
    return count;
}

function resetAdvancedJobFilters(render = true) {
    [jobEmploymentFilter, jobCommuteFilter, jobShiftFilter, jobMaxTravelFilter,
        jobSponsorshipFilter, jobClearanceFilter, jobLicenseFilter, jobConditionsFilter]
        .filter(Boolean)
        .forEach(control => { control.value = ""; });
    [jobMinAnnualCompensation, jobMinHourlyRate]
        .filter(Boolean)
        .forEach(control => { control.value = ""; });
    if (jobIncludeUnknown) jobIncludeUnknown.checked = true;
    if (render) renderFilteredJobs();
}

function jobRequirementSummary(job) {
    const facets = job.filter_facets || {};
    const signals = [];
    if (facets.travel_required === true) {
        signals.push(facets.travel_percent === null || facets.travel_percent === undefined
            ? "Travel required"
            : `Up to ${facets.travel_percent}% travel`);
    }
    const shiftTags = Array.isArray(facets.shift_tags) ? facets.shift_tags : [];
    if (shiftTags.includes("night")) signals.push("Night shift");
    else if (shiftTags.includes("rotating")) signals.push("Rotating shift");
    else if (shiftTags.includes("evening")) signals.push("Evening shift");
    if (shiftTags.includes("on_call")) signals.push("On call");
    if (facets.sponsorship === "unavailable") signals.push("No sponsorship");
    if (facets.sponsorship === "available") signals.push("Sponsorship available");
    if (Number(facets.clearance_rank) > 0) {
        const clearanceLabels = { 1: "Public Trust", 2: "Secret clearance", 3: "Top Secret clearance", 4: "TS/SCI" };
        signals.push(clearanceLabels[Number(facets.clearance_rank)] || "Clearance required");
    }
    const licenseTags = Array.isArray(facets.license_tags) ? facets.license_tags : [];
    if (licenseTags.length) {
        const licenseLabels = {
            registered_nurse: "RN license", commercial_driver: "CDL", driver: "Driver’s license",
            cpa: "CPA", professional_engineer: "PE license", teaching: "Teaching license",
            legal: "Bar admission", medical: "Medical license", other: "Professional license"
        };
        signals.push(`${licenseTags.slice(0, 2).map(tag => licenseLabels[tag] || tag.replaceAll("_", " ")).join(" / ")} required`);
    }
    if (facets.physical_conditions === true) signals.push("Physical / outdoor work");
    return signals.slice(0, 4).join(" · ");
}

function renderFilteredJobs(revealJobId = null) {
    jobsTableBody.replaceChildren();
    const revealedJob = revealJobId
        ? loadedJobs.find(job => Number(job.id) === Number(revealJobId))
        : null;
    const viewChanges = [];
    if (revealedJob) {
        const currentMinimum = Number(jobMinScore?.value || 40);
        const revealedScore = revealedJob.match_score === null ? null : Number(revealedJob.match_score);
        if (revealedScore !== null && revealedScore < currentMinimum) {
            let showAllOption = Array.from(jobMinScore.options).find(option => option.value === "0");
            if (!showAllOption) {
                showAllOption = new Option("All scores (imported job)", "0");
                jobMinScore.prepend(showAllOption);
            }
            jobMinScore.value = "0";
            viewChanges.push("The minimum-score filter was changed to All scores so the imported job is visible.");
        }
        const statusFilter = jobStatusFilter?.value || "";
        const statusMatches = !statusFilter
            || (statusFilter === "applied" && ["applied", "interview", "offer", "rejected", "withdrawn", "closed"].includes(revealedJob.status))
            || statusFilter === revealedJob.status;
        if (!statusMatches) {
            jobStatusFilter.value = "";
            viewChanges.push("The status filter was reset to show the imported job.");
        }
        if (!jobMatchesAdvancedFilters(revealedJob)) {
            resetAdvancedJobFilters(false);
            viewChanges.push("Advanced filters were reset so the imported job is visible.");
        }
    }
    const minimumScore = Number(jobMinScore?.value || 40);
    const statusFilter = jobStatusFilter?.value || "";
    const advancedFilters = currentAdvancedJobFilters();
    let jobs = loadedJobs.filter(job => job.match_score === null || Number(job.match_score) >= minimumScore);
    const afterMinimumScore = jobs.length;
    const unscoredJobs = loadedJobs.filter(job => job.match_score === null).length;
    if (statusFilter === "applied") {
        jobs = jobs.filter(job => ["applied", "interview", "offer", "rejected", "withdrawn", "closed"].includes(job.status));
    } else if (statusFilter) {
        jobs = jobs.filter(job => job.status === statusFilter);
    }
    jobs = jobs.filter(job => jobMatchesAdvancedFilters(job, advancedFilters));
    const order = jobSortOrder?.value || "score_desc";
    jobs.sort((a, b) => order === "company"
        ? String(a.company).localeCompare(String(b.company))
        : order === "freshness"
            ? Number(a.freshness?.posted_age_days ?? 99999) - Number(b.freshness?.posted_age_days ?? 99999)
        : order === "newest"
            ? String(b.date_found || "").localeCompare(String(a.date_found || ""))
            : Number(b.match_score ?? -1) - Number(a.match_score ?? -1));
    const activeAdvancedFilters = updateAdvancedJobFilterSummary(advancedFilters);
    const resultSummary = `${loadedJobs.length} saved jobs before filtering; ${afterMinimumScore} remain after the minimum match filter (${minimumScore}%). ${jobs.length} shown after all filters.${unscoredJobs ? ` Includes ${unscoredJobs} unscored jobs, which are kept visible.` : ""}`;
    const resultCount = document.getElementById("job-result-count");
    if (resultCount) {
        const filterSummary = activeAdvancedFilters ? ` · ${activeAdvancedFilters} advanced` : "";
        resultCount.textContent = `${resultSummary}${filterSummary}`;
    }
    if (jobResultsStatus) {
        jobResultsStatus.textContent = resultSummary;
    }

    if (jobs.length === 0) {
        renderEmptyTableState(jobsTableBody, 7, "fa-solid fa-briefcase", t("search.no_match"));
        return viewChanges.join(" ");
    }
    jobs.forEach(job => jobsTableBody.appendChild(buildJobRow(job)));
    if (revealedJob) {
        requestAnimationFrame(() => {
            const row = jobsTableBody.querySelector(`[data-job-id="${Number(revealedJob.id)}"]`);
            if (!row) return;
            row.classList.add("job-row-revealed");
            row.focus({ preventScroll: true });
            row.scrollIntoView({
                behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
                block: "center"
            });
            window.setTimeout(() => row.classList.remove("job-row-revealed"), 5000);
        });
    }
    return viewChanges.join(" ");
}

function buildJobRow(job) {
    const jobId = Number(job.id);
    const tr = createElement("tr");
    tr.dataset.jobId = String(jobId);
    tr.tabIndex = -1;
    const companyCell = createElement("td");
    companyCell.appendChild(createElement("strong", "", String(job.company || "Unknown company")));
    tr.appendChild(companyCell);
    tr.appendChild(createElement("td", "", String(job.title || "Untitled role")));

    const detailsCell = createElement("td", "job-details-cell");
    const badgeRow = createElement("div", "job-badge-row");
    const freshBadge = formatFreshnessBadge(job);
    if (freshBadge) {
        badgeRow.appendChild(createElement("span", `freshness-badge ${freshBadge.variant}`, freshBadge.text));
    }
    const provenance = job.provenance || {};
    const primarySource = provenance.primary_source || job.source || "unknown source";
    const alsoSeenOn = Array.isArray(provenance.also_seen_on)
        ? provenance.also_seen_on.filter(src => src && src !== primarySource)
        : [];
    const provenanceText = alsoSeenOn.length
        ? `${formatSourceLabel(primarySource)} · +${alsoSeenOn.length} source${alsoSeenOn.length === 1 ? "" : "s"}`
        : formatSourceLabel(primarySource);
    const provBadge = createElement("span", "provenance-badge", provenanceText);
    if (alsoSeenOn.length) {
        provBadge.title = `Also seen on: ${alsoSeenOn.map(formatSourceLabel).join(", ")}`;
    }
    badgeRow.appendChild(provBadge);
    if (provenance.uncertain_duplicate) {
        const dupBadge = createElement("span", "provenance-badge uncertain-duplicate", "Possible duplicate");
        dupBadge.title = "Similar title and location appeared on another listing; preserved for your review.";
        badgeRow.appendChild(dupBadge);
    }
    detailsCell.appendChild(badgeRow);

    const arrangementLabel = [job.work_arrangement, job.employment_type]
        .filter(Boolean)
        .map(value => String(value).replaceAll("_", " "))
        .join(" · ");
    const locationLine = arrangementLabel
        ? `${job.location || "Location not listed"} · ${arrangementLabel}`
        : (job.location || "Location not listed");
    detailsCell.appendChild(createElement("span", "job-location-line", locationLine));

    if (job.compensation) {
        detailsCell.appendChild(createElement("span", "job-compensation-line", String(job.compensation)));
    }

    const fit = job.fit_breakdown || {};
    const matchedSkills = Array.isArray(fit.matched_skills) ? fit.matched_skills : [];
    const missingReqs = Array.isArray(fit.missing_requirements) ? fit.missing_requirements : [];
    if (matchedSkills.length) {
        detailsCell.appendChild(createElement("span", "job-skills-preview", `Matched: ${matchedSkills.slice(0, 4).join(", ")}`));
    }
    if (missingReqs.length) {
        detailsCell.appendChild(createElement("span", "job-gaps-preview", `Missing: ${missingReqs.slice(0, 3).join(", ")}`));
    }

    const dealbreakers = Array.isArray(fit.dealbreakers) ? fit.dealbreakers : [];
    if (dealbreakers.length) {
        const dbRow = createElement("div", "job-dealbreakers-row");
        dealbreakers.slice(0, 3).forEach(code => {
            dbRow.appendChild(createElement("span", "dealbreaker-pill", formatDealbreakerLabel(code)));
        });
        detailsCell.appendChild(dbRow);
    }

    const requirementSummary = jobRequirementSummary(job);
    if (requirementSummary) {
        detailsCell.appendChild(createElement("span", "job-requirements", requirementSummary));
    }
    tr.appendChild(detailsCell);

    const hasScore = job.match_score !== null && job.match_score !== undefined;
    const score = hasScore ? Number(job.match_score) : null;
    const scoreClass = !hasScore ? "unscored" : score >= 80 ? "high" : score >= 50 ? "medium" : "low";
    const scoreCell = createElement("td", "job-score-cell");
    scoreCell.appendChild(createElement("span", `match-badge ${scoreClass}`, hasScore ? `${score}%` : "Unscored"));
    if (hasScore && fit.score_source === "deterministic_only") {
        scoreCell.appendChild(createElement("span", "score-source-badge offline", "Profile match (offline)"));
    } else if (hasScore && fit.score_source === "ai_plus_deterministic") {
        scoreCell.appendChild(createElement("span", "score-source-badge ai", "AI + profile match"));
    }
    tr.appendChild(scoreCell);

    const linkCell = createElement("td");
    const parsedUrl = safeHttpUrl(job.url);
    if (parsedUrl) {
        const link = createElement("a", "job-link");
        link.href = parsedUrl.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.append(createElement("i", "fa-solid fa-arrow-up-right-from-square"), document.createTextNode(` ${parsedUrl.hostname.replace("www.", "")}`));
        linkCell.appendChild(link);
    } else {
        linkCell.appendChild(createElement("span", "text-muted", "Invalid link"));
    }
    tr.appendChild(linkCell);

    const statusLabels = {
        matched: t("job.status.matched"), tailored: t("job.status.tailored"),
        form_filled: t("job.status.form_filled"), submitted: t("job.status.submitted"),
        applied: t("job.status.applied"), interview: t("job.status.interview"),
        offer: t("job.status.offer"), rejected: t("job.status.rejected"),
        withdrawn: t("job.status.withdrawn"), closed: t("job.status.closed")
    };
    const statusClass = job.status === "matched" ? "badge-matched"
        : ["tailored", "form_filled", "submitted"].includes(job.status) ? "badge-tailored" : "badge-applied";
    const statusCell = createElement("td");
    statusCell.appendChild(createElement("span", `badge ${statusClass}`, statusLabels[job.status] || String(job.status)));
    tr.appendChild(statusCell);

    const actionsCell = createElement("td", "actions-col");
    const actions = createElement("div", "table-actions");
    actions.appendChild(createActionButton(t("job.action.details"), "fa-solid fa-sliders", "btn btn-secondary btn-sm job-match-details-btn", () => showJobMatchDetails(jobId), "View match breakdown and posting details"));
    if (job.status === "matched") {
        actions.appendChild(createActionButton(t("job.action.tailor"), "fa-solid fa-wand-magic-sparkles", "btn btn-secondary btn-sm", () => tailorResumeForJob(jobId)));
        actions.appendChild(createActionButton(t("job.action.mark_applied"), "fa-solid fa-circle-check", "btn btn-secondary btn-sm", () => openLifecycleEditor(jobId)));
    } else if (["tailored", "form_filled", "submitted"].includes(job.status)) {
        actions.appendChild(createActionButton(t("job.action.view"), "fa-solid fa-eye", "btn btn-secondary btn-sm", () => viewTailoredMaterials(jobId)));
        actions.appendChild(createActionButton(t("job.action.apply"), "fa-solid fa-arrow-up-right-from-square", "btn btn-primary btn-sm", () => viewTailoredMaterials(jobId)));
        actions.appendChild(createActionButton(t("job.action.mark_applied"), "fa-solid fa-circle-check", "btn btn-secondary btn-sm", () => openLifecycleEditor(jobId)));
    } else {
        if (job.has_materials) {
            actions.appendChild(createActionButton(t("job.action.view"), "fa-solid fa-eye", "btn btn-secondary btn-sm", () => viewTailoredMaterials(jobId)));
        }
        actions.appendChild(createActionButton(t("job.action.update"), "fa-solid fa-pen", "btn btn-secondary btn-sm", () => openLifecycleEditor(jobId)));
    }
    actions.appendChild(createActionButton("", "fa-solid fa-rotate", "btn btn-secondary btn-sm btn-icon-only", () => verifyJobPosting(jobId), "Verify listing is active"));
    actions.appendChild(createActionButton("", "fa-solid fa-trash", "btn btn-danger btn-sm btn-icon-only", () => deleteJobRecord(jobId), "Delete Job"));
    actionsCell.appendChild(actions);
    tr.appendChild(actionsCell);
    return tr;
}

const SOURCE_DISPLAY_LABELS = {
    greenhouse: "Greenhouse",
    lever: "Lever",
    ashby: "Ashby",
    smartrecruiters: "SmartRecruiters",
    workday: "Workday",
    remotive: "Remotive",
    arbeitnow: "Arbeitnow",
    himalayas: "Himalayas",
    themuse: "The Muse",
    weworkremotely: "We Work Remotely",
    jobicy: "Jobicy",
    jobaps: "JobAps",
    usajobs: "USAJOBS",
    adzuna: "Adzuna",
    udayton: "Univ. of Dayton",
    ziprecruiter: "ZipRecruiter",
    serpapi: "SerpAPI",
    brave: "Brave Search",
    serper: "Serper",
    manual: "Manual Import"
};

const DEALBREAKER_LABELS = {
    "clearance_required:ts_sci": "TS/SCI clearance required",
    "clearance_required:top_secret": "Top Secret clearance required",
    "clearance_required:secret": "Secret clearance required",
    "sponsorship:unavailable": "No visa sponsorship",
    "license_required:registered_nurse": "RN license required",
    "license_required:cpa": "CPA license required",
    "license_required:pe": "PE license required"
};

function formatSourceLabel(source) {
    const key = String(source || "").trim().toLowerCase();
    return SOURCE_DISPLAY_LABELS[key] || String(source || "unknown source");
}

function formatDealbreakerLabel(code) {
    const key = String(code || "").trim();
    return DEALBREAKER_LABELS[key] || key.replaceAll(":", " — ").replaceAll("_", " ");
}

function isClosingSoon(closingAt) {
    if (!closingAt) return false;
    const ms = Date.parse(String(closingAt));
    if (!Number.isFinite(ms)) return false;
    const diffDays = (ms - Date.now()) / 86400000;
    return diffDays >= 0 && diffDays <= 7;
}

function formatFreshnessBadge(job) {
    const fresh = job?.freshness || {};
    if (isClosingSoon(fresh.closing_at)) {
        return { text: "Closing soon", variant: "closing-soon" };
    }
    const label = fresh.label || job?.fit_breakdown?.freshness_label || "";
    if (!label) return null;
    if (label === "New (<48h)") return { text: label, variant: "new" };
    if (label === "Recent (<7d)") return { text: label, variant: "recent" };
    if (label === "Active (<30d)") return { text: label, variant: "active" };
    return { text: label, variant: "muted" };
}

function showJobMatchDetails(jobId) {
    const job = currentJobs.get(Number(jobId));
    if (!job || !jobMatchDetailsModal || !jobMatchDetailsBody) return;
    if (jobMatchDetailsSubtitle) {
        jobMatchDetailsSubtitle.textContent = `${job.company || "Unknown company"} — ${job.title || "Untitled role"}`;
    }
    jobMatchDetailsBody.replaceChildren();

    const fit = job.fit_breakdown || {};
    const fresh = job.freshness || {};
    const provenance = job.provenance || {};
    const subScores = fit.sub_scores || {};

    const overview = createElement("div", "match-details-overview");
    const hasScore = job.match_score !== null && job.match_score !== undefined;
    const scoreText = hasScore ? `${Number(job.match_score)}%` : "Unscored";
    const scoreClass = !hasScore ? "unscored" : Number(job.match_score) >= 80 ? "high" : Number(job.match_score) >= 50 ? "medium" : "low";
    overview.appendChild(createElement("span", `match-badge ${scoreClass}`, scoreText));
    if (fit.score_source === "deterministic_only") {
        overview.appendChild(createElement("span", "score-source-badge offline", "Profile match (offline)"));
    } else if (fit.score_source === "ai_plus_deterministic") {
        overview.appendChild(createElement("span", "score-source-badge ai", "AI + profile match"));
    }
    const freshBadge = formatFreshnessBadge(job);
    if (freshBadge) {
        overview.appendChild(createElement("span", `freshness-badge ${freshBadge.variant}`, freshBadge.text));
    }
    const parsedUrl = safeHttpUrl(job.url);
    if (parsedUrl) {
        const link = createElement("a", "btn btn-secondary btn-sm");
        link.href = parsedUrl.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.append(createElement("i", "fa-solid fa-arrow-up-right-from-square"), document.createTextNode(" Open Posting"));
        overview.appendChild(link);
    }
    jobMatchDetailsBody.appendChild(overview);

    const metaGrid = createElement("dl", "match-details-meta");
    const addMeta = (label, value) => {
        if (!value) return;
        metaGrid.append(createElement("dt", "", label), createElement("dd", "", String(value)));
    };
    addMeta("Location", job.location || "Not listed");
    addMeta("Arrangement", [job.work_arrangement, job.employment_type].filter(Boolean).map(v => String(v).replaceAll("_", " ")).join(" · "));
    addMeta("Compensation", job.compensation || "Not listed");
    addMeta("Primary source", formatSourceLabel(provenance.primary_source || job.source || "unknown"));
    if (Array.isArray(provenance.also_seen_on) && provenance.also_seen_on.length) {
        addMeta("Also seen on", provenance.also_seen_on.map(formatSourceLabel).join(", "));
    }
    addMeta("First seen", provenance.first_seen_at || job.date_found || "Unknown");
    addMeta("Last seen", provenance.last_seen_at || job.last_checked_at || "");
    if (fresh.posted_at) addMeta("Posted", fresh.posted_at);
    if (fresh.closing_at) addMeta("Closing", fresh.closing_at);
    jobMatchDetailsBody.appendChild(metaGrid);

    if (provenance.uncertain_duplicate) {
        const dupWarn = createElement("div", "backup-security-notice destructive-notice margin-top-sm");
        dupWarn.appendChild(createElement("i", "fa-solid fa-triangle-exclamation"));
        const dupBody = createElement("div");
        dupBody.appendChild(createElement("strong", "", "Possible duplicate posting"));
        dupBody.appendChild(createElement("p", "", "Another listing with the same company, title, and location was found with a different requisition ID or URL. Both are kept for your review."));
        dupWarn.appendChild(dupBody);
        jobMatchDetailsBody.appendChild(dupWarn);
    }

    const dealbreakers = Array.isArray(fit.dealbreakers) ? fit.dealbreakers : [];
    if (dealbreakers.length) {
        const dbSection = createElement("section", "match-details-section");
        dbSection.appendChild(createElement("h3", "", "Dealbreaker Alerts"));
        const dbRow = createElement("div", "job-dealbreakers-row");
        dealbreakers.forEach(code => dbRow.appendChild(createElement("span", "dealbreaker-pill", formatDealbreakerLabel(code))));
        dbSection.appendChild(dbRow);
        jobMatchDetailsBody.appendChild(dbSection);
    }

    const breakdownSection = createElement("section", "match-details-section");
    breakdownSection.appendChild(createElement("h3", "", `Profile Fit Breakdown (${Number(fit.deterministic_score ?? 0)} / 100)`));
    const bars = createElement("div", "subscore-list");
    [
        ["Role fit", Number(subScores.role_fit ?? 0), 35],
        ["Skills overlap", Number(subScores.skills_overlap ?? 0), 30],
        ["Location / commute", Number(subScores.location_commute ?? 0), 15],
        ["Freshness", Number(subScores.freshness ?? 0), 10],
        ["Compensation", Number(subScores.compensation_fit ?? 0), 10]
    ].forEach(([label, val, max]) => {
        const row = createElement("div", "subscore-row");
        const header = createElement("div", "subscore-header");
        header.append(createElement("span", "", label), createElement("strong", "", `${val} / ${max}`));
        const track = createElement("div", "subscore-track");
        const fill = createElement("div", "subscore-fill");
        fill.style.width = `${Math.max(0, Math.min(100, Math.round((val / max) * 100)))}%`;
        track.appendChild(fill);
        row.append(header, track);
        bars.appendChild(row);
    });
    breakdownSection.appendChild(bars);
    jobMatchDetailsBody.appendChild(breakdownSection);

    const skillsSection = createElement("section", "match-details-section match-skills-columns");
    const matchedCol = createElement("div");
    matchedCol.appendChild(createElement("h3", "", "Matched Skills"));
    const matchedChips = createElement("div", "skill-chip-list");
    const matchedSkills = Array.isArray(fit.matched_skills) ? fit.matched_skills : [];
    if (matchedSkills.length) {
        matchedSkills.forEach(skill => matchedChips.appendChild(createElement("span", "skill-chip matched", String(skill))));
    } else {
        matchedChips.appendChild(createElement("span", "text-muted", "None detected"));
    }
    matchedCol.appendChild(matchedChips);

    const missingCol = createElement("div");
    missingCol.appendChild(createElement("h3", "", "Missing Requirements"));
    const missingChips = createElement("div", "skill-chip-list");
    const missingSkills = Array.isArray(fit.missing_requirements) ? fit.missing_requirements : [];
    if (missingSkills.length) {
        missingSkills.forEach(skill => missingChips.appendChild(createElement("span", "skill-chip missing", String(skill))));
    } else {
        missingChips.appendChild(createElement("span", "text-muted", "None detected"));
    }
    missingCol.appendChild(missingChips);
    skillsSection.append(matchedCol, missingCol);
    jobMatchDetailsBody.appendChild(skillsSection);

    if (job.match_analysis) {
        const analysisSection = createElement("section", "match-details-section");
        analysisSection.appendChild(createElement("h3", "", "Match Analysis"));
        analysisSection.appendChild(createElement("p", "match-details-analysis", String(job.match_analysis)));
        jobMatchDetailsBody.appendChild(analysisSection);
    }

    if (job.description) {
        const descSection = createElement("section", "match-details-section");
        descSection.appendChild(createElement("h3", "", "Posting Description"));
        descSection.appendChild(createElement("pre", "job-details-description", String(job.description)));
        jobMatchDetailsBody.appendChild(descSection);
    }

    openAccessibleModal(jobMatchDetailsModal, document.getElementById("close-job-match-details-modal"));
}

function hideJobMatchDetailsModal() {
    closeAccessibleModal(jobMatchDetailsModal);
}

async function verifyJobPosting(jobId) {
    const operation = showCancellableLoading("Verifying Listing...", "Rechecking the employer posting without changing application history.");
    try {
        const response = await fetch(`${API_URL}/api/jobs/${jobId}/verify`, {
            method: "POST",
            headers: operationHeaders(operation)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not verify listing.");
        hideLoading();
        if (result.cancelled) {
            logActivity("Listing Verification Stopped", result.message, "warning");
            alert(result.message);
            return;
        }
        await Promise.all([loadJobs(), loadLogs()]);
        logActivity("Listing Verification", result.message, result.expired ? "warning" : "success");
        alert(result.message);
    } catch (error) {
        hideLoading();
        alert(error.message);
    }
}

async function loadSavedSearches() {
    if (!savedSearchSelect) return;
    const response = await fetch(`${API_URL}/api/saved-searches`);
    if (!response.ok) return;
    const searches = await response.json();
    savedSearchSelect.replaceChildren(new Option(t("search.saved.select"), ""));
    searches.forEach(search => {
        const option = new Option(search.name, String(search.id));
        option.dataset.keywords = search.keywords;
        option.dataset.titleAlternatives = String(!!search.title_alternatives);
        option.dataset.location = search.location;
        option.dataset.frequency = search.schedule_frequency || "none";
        option.dataset.searchScope = search.search_scope || "title";
        option.dataset.expandMetro = String(!!search.expand_metro);
        option.dataset.remoteOnly = String(!!search.remote_only);
        savedSearchSelect.appendChild(option);
    });
    deleteSavedSearchBtn.disabled = true;
}

function selectSavedSearch() {
    const option = savedSearchSelect.selectedOptions[0];
    const selected = !!option?.value;
    deleteSavedSearchBtn.disabled = !selected;
    if (selected) {
        sKeywords.value = option.dataset.keywords || "";
        document.getElementById("s-title-alternatives").checked = option.dataset.titleAlternatives === "true";
        sLocation.value = option.dataset.location || "";
        savedSearchFrequency.value = option.dataset.frequency || "none";
        const scopeEl = document.getElementById("s-search-scope");
        if (scopeEl) scopeEl.checked = option.dataset.searchScope === "title_and_duties";
        const metroEl = document.getElementById("s-expand-metro");
        if (metroEl) metroEl.checked = option.dataset.expandMetro === "true";
        const remoteEl = document.getElementById("s-remote-only");
        if (remoteEl) remoteEl.checked = option.dataset.remoteOnly === "true";
        void updateSearchTitlePlan();
    }
}

async function checkDueSavedSearches() {
    if (!savedSearchAlerts) return;
    try {
        const response = await fetch(`${API_URL}/api/saved-searches/due`);
        if (!response.ok) return;
        const due = await response.json();
        savedSearchAlerts.replaceChildren();
        if (!due.length) {
            savedSearchAlerts.hidden = true;
            return;
        }
        savedSearchAlerts.hidden = false;
        savedSearchAlerts.appendChild(createElement("strong", "", "Saved searches are due"));
        const list = createElement("ul", "margin-top-sm");
        due.forEach(search => list.appendChild(createElement("li", "", `${search.name} (${search.schedule_frequency})`)));
        savedSearchAlerts.appendChild(list);
    } catch (error) {
        console.error("Could not check saved-search reminders", error);
    }
}

async function deleteSelectedSavedSearch() {
    const searchId = Number(savedSearchSelect.value);
    if (!searchId || !confirm("Remove this saved search? Existing jobs will not be affected.")) return;
    const response = await fetch(`${API_URL}/api/saved-searches/${searchId}`, { method: "DELETE" });
    if (response.ok) await loadSavedSearches();
}

// Delete Job Record from Database
async function deleteJobRecord(jobId) {
    if (!confirm("Are you sure you want to delete this job posting from your list? Any tailored materials or logs associated with this job will also be removed.")) {
        return;
    }
    
    showLoading("Deleting Job...", "Removing the posting from your local database.");
    try {
        const res = await fetch(`${API_URL}/api/jobs/${jobId}`, {
            method: "DELETE"
        });
        const result = await res.json();
        hideLoading();
        
        if (result.success) {
            logActivity("Job Deleted", `Removed Job ID #${jobId} from listings.`, "warning");
            await loadJobs();
            await loadLogs();
            await updateDashboardStats();
        } else {
            const errorMsg = result.detail || result.error || "Unknown error";
            alert("Failed to delete job: " + errorMsg);
        }
    } catch (e) {
        hideLoading();
        console.error(e);
        logActivity("Error Deleting Job", `Failed to call delete API for Job ID #${jobId}`, "error");
        alert("An error occurred trying to delete the job.");
    }
}

function formatSearchClock(totalSeconds) {
    const seconds = Math.max(0, Math.floor(totalSeconds));
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const remainingSeconds = seconds % 60;
    return hours > 0
        ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(remainingSeconds).padStart(2, "0")}`
        : `${String(minutes).padStart(2, "0")}:${String(remainingSeconds).padStart(2, "0")}`;
}

function renderTailorProgress(status) {
    const now = Date.now();
    const message = createElement(
        "div",
        "tailor-progress-message",
        status?.message || "Tailoring work is in progress."
    );
    const metrics = createElement("div", "tailor-progress-metrics");
    const addMetric = (label, value) => {
        metrics.append(
            createElement("span", "tailor-progress-label", label),
            createElement("span", "tailor-progress-value", value)
        );
    };
    const startedAt = Date.parse(status?.started_at || "");
    addMetric("Elapsed", Number.isFinite(startedAt)
        ? formatSearchClock((now - startedAt) / 1000)
        : "--:--");
    const lastProgressAt = Date.parse(status?.last_progress_at || "");
    addMetric("Last progress", Number.isFinite(lastProgressAt)
        ? `${formatSearchClock((now - lastProgressAt) / 1000)} ago`
        : "waiting");
    const completed = Number(status?.completed);
    const total = Number(status?.total);
    let stepValue = "in progress";
    if (status?.phase === "cancelled") stepValue = "stopped";
    if (status?.phase === "failed") stepValue = "not completed";
    if (status?.completed !== null && status?.total !== null
        && Number.isFinite(completed) && Number.isFinite(total) && total > 0) {
        stepValue = `${Math.max(0, completed)} / ${Math.max(0, total)}`;
    }
    addMetric("Step", stepValue);
    loadingSubtitle.classList.remove("search-progress-status");
    loadingSubtitle.classList.add("tailor-progress-status");
    loadingSubtitle.replaceChildren(message, metrics);
}

function showTailorProgress(status, operation) {
    if (activeLoadingOperation !== operation || status?.kind !== "tailor") return;
    operation.lastStatus = status;
    if (operation.stopWhenActive && status.stop_requested !== true
        && status.phase !== "saving_materials") {
        operation.stopWhenActive = false;
        void stopActiveLoadingOperation();
        return;
    }
    if (status.stop_requested === true) operation.stopWhenActive = false;
    const stopping = status.stop_requested === true || operation.stopRequested;
    const saving = status.phase === "saving_materials";
    if (saving) operation.stopWhenActive = false;
    loadingTitle.innerText = stopping ? t("common.stopping") : t("materials.tailoring.title");
    renderTailorProgress(status);
    loadingActions.hidden = saving;
    stopLoadingBtn.disabled = stopping || saving;
    const announcedPhase = stopping ? "stopping" : status.phase;
    if (announcedPhase !== lastAnnouncedTailorPhase) {
        lastAnnouncedTailorPhase = announcedPhase;
        announce(`${loadingTitle.innerText} ${status.message}`);
    }
}

function stopTailorStatusPolling(operation = null) {
    if (operation && activeLoadingOperation && activeLoadingOperation !== operation) return;
    tailorStatusPollGeneration += 1;
    tailorStatusPollInFlightGeneration = null;
    lastAnnouncedTailorPhase = null;
    if (tailorStatusPollTimer !== null) {
        clearInterval(tailorStatusPollTimer);
        tailorStatusPollTimer = null;
    }
}

async function pollTailorStatus(operation, generation) {
    if (activeLoadingOperation !== operation || generation !== tailorStatusPollGeneration) return;
    if (tailorStatusPollInFlightGeneration === generation) return;
    tailorStatusPollInFlightGeneration = generation;
    try {
        const response = await fetch(
            `${API_URL}/api/operations/${operation.id}/status`,
            { cache: "no-store" }
        );
        if (activeLoadingOperation !== operation || generation !== tailorStatusPollGeneration) return;
        if (response.status === 404) return;
        const status = await response.json();
        if (!response.ok) throw new Error(status.detail || "Tailoring status is temporarily unavailable.");
        showTailorProgress(status, operation);
    } catch (error) {
        if (activeLoadingOperation === operation && generation === tailorStatusPollGeneration) {
            console.error("Error polling tailoring status:", error);
        }
    } finally {
        if (tailorStatusPollInFlightGeneration === generation) {
            tailorStatusPollInFlightGeneration = null;
        }
    }
}

function startTailorStatusPolling(operation) {
    stopTailorStatusPolling();
    const generation = tailorStatusPollGeneration;
    tailorStatusPollTimer = setInterval(
        () => void pollTailorStatus(operation, generation),
        1000
    );
    void pollTailorStatus(operation, generation);
}

function finishTailorProgress(operation, outcome, message) {
    stopTailorStatusPolling(operation);
    if (activeLoadingOperation !== operation) return;
    const completed = outcome === "completed" || outcome === "completed_with_review";
    const prior = operation.lastStatus || {};
    const status = {
        kind: "tailor",
        phase: outcome,
        message,
        started_at: prior.started_at || new Date().toISOString(),
        last_progress_at: new Date().toISOString(),
        completed: completed ? 5 : null,
        total: completed ? 5 : null,
        stop_requested: outcome === "cancelled"
    };
    loadingTitle.innerText = completed
        ? (outcome === "completed_with_review" ? "Tailoring Complete — Review Needed" : "Tailoring Complete")
        : (outcome === "cancelled" ? "Tailoring Stopped" : "Tailoring Failed");
    loadingActions.hidden = true;
    renderTailorProgress(status);
    announce(`${loadingTitle.innerText} ${message}`);
}

function renderSearchProgress(activeSearch) {
    const now = Date.now();
    const message = createElement(
        "div",
        "search-progress-message",
        activeSearch?.message || "Search work is in progress."
    );
    const metrics = createElement("div", "search-progress-metrics");
    const addMetric = (label, value) => {
        metrics.append(
            createElement("span", "search-progress-label", label),
            createElement("span", "search-progress-value", value)
        );
    };
    const startedAt = Date.parse(activeSearch?.started_at || "");
    addMetric("Elapsed", Number.isFinite(startedAt)
        ? formatSearchClock((now - startedAt) / 1000)
        : "--:--");
    const lastProgressAt = Date.parse(activeSearch?.last_progress_at || "");
    addMetric("Last progress", Number.isFinite(lastProgressAt)
        ? `${formatSearchClock((now - lastProgressAt) / 1000)} ago`
        : "waiting");
    const lastHeartbeatAt = Date.parse(activeSearch?.last_heartbeat_at || "");
    addMetric("Worker check-in", Number.isFinite(lastHeartbeatAt)
        ? `${formatSearchClock((now - lastHeartbeatAt) / 1000)} ago`
        : "waiting");
    const completed = Number(activeSearch?.completed);
    const total = Number(activeSearch?.total);
    addMetric("Step", Number.isFinite(total) && total > 0 && Number.isFinite(completed)
        ? `${Math.max(0, completed)} / ${Math.max(0, total)}`
        : "in progress");
    const attempt = Number(activeSearch?.attempt);
    const maxAttempts = Number(activeSearch?.max_attempts);
    addMetric("Worker claim", Number.isFinite(attempt) && Number.isFinite(maxAttempts) && attempt > 0
        ? `${attempt} / ${maxAttempts}`
        : "waiting");
    loadingSubtitle.classList.add("search-progress-status");
    loadingSubtitle.replaceChildren(message, metrics);
}

function showRecoveredSearch(status) {
    if (!activeLoadingOperation) {
        showLoading(
            t("search.loading.title"),
            status.active_search?.message || "Search work is in progress.",
            {
                id: null,
                kind: "search",
                stopRequested: status.active_search?.stop_requested === true,
                cancelUrl: `${API_URL}/api/jobs/search/cancel`
            }
        );
    }
    if (activeLoadingOperation?.kind !== "search") return;
    loadingTitle.innerText = status.active_search?.stop_requested
        ? t("common.stopping")
        : t("search.loading.title");
    renderSearchProgress(status.active_search);
    const stopping = status.active_search?.stop_requested === true
        || activeLoadingOperation.stopRequested;
    const announcedPhase = stopping ? "stopping" : (status.active_search?.phase || "searching");
    if (announcedPhase !== lastAnnouncedSearchPhase) {
        lastAnnouncedSearchPhase = announcedPhase;
        announce(`${loadingTitle.innerText} ${status.active_search?.message || "Search work is in progress."}`);
    }
    stopLoadingBtn.disabled = stopping;
    if (stopping) {
        stopLoadingBtn.replaceChildren(
            createElement("i", "fa-solid fa-spinner fa-spin"),
            document.createTextNode(` ${t("common.stopping")}`)
        );
    }
}

async function finishObservedSearch(status, generation) {
    if (generation !== searchStatusPollGeneration) return;
    searchStatusPollGeneration += 1;
    searchWasObservedActive = false;
    lastAnnouncedSearchPhase = null;
    if (searchStatusPollTimer !== null) {
        clearInterval(searchStatusPollTimer);
        searchStatusPollTimer = null;
    }
    if (activeLoadingOperation?.kind === "search") hideLoading();
    await loadJobs();
    await updateDashboardStats();
    if (status.last_result?.cancelled) {
        logActivity("Job Search Stopped", status.last_result.message, "warning");
    } else if (status.last_result?.success === false) {
        logActivity("Search Failed", status.last_result.error || "Search did not complete.", "error");
        alert(status.last_result.error || t("search.failed"));
    } else {
        logActivity(
            status.last_result?.partial ? "Job Search Partially Complete" : "Job Search Complete",
            status.last_result?.message || `Search complete. ${Number(status.last_result?.jobs_added) || 0} new matches saved.`,
            status.last_result?.partial ? "warning" : "success"
        );
    }
    renderProviderAlerts(status.last_result);
    announce(status.last_result?.error || status.last_result?.message || "Search complete.");
    await refreshSourceDiagnosticCount();
}

async function pollSearchStatus(generation = searchStatusPollGeneration) {
    if (searchStatusPollInFlightGeneration === generation) return;
    searchStatusPollInFlightGeneration = generation;
    try {
        const response = await fetch(`${API_URL}/api/jobs/status`, { cache: "no-store" });
        const status = await response.json();
        if (generation !== searchStatusPollGeneration) return;
        if (!response.ok) throw new Error(status.detail || "Search status is temporarily unavailable.");
        if (status.searching) {
            searchWasObservedActive = true;
            showRecoveredSearch(status);
            return;
        }
        if (searchWasObservedActive) {
            await finishObservedSearch(status, generation);
        } else if (searchStatusPollTimer !== null) {
            clearInterval(searchStatusPollTimer);
            searchStatusPollTimer = null;
        }
    } catch (error) {
        if (generation !== searchStatusPollGeneration) return;
        if (activeLoadingOperation?.kind === "search") {
            loadingSubtitle.classList.remove("search-progress-status");
            loadingSubtitle.innerText = error.message || "Search status is temporarily unavailable. Retrying...";
        }
        console.error("Error polling search status:", error);
    } finally {
        if (searchStatusPollInFlightGeneration === generation) {
            searchStatusPollInFlightGeneration = null;
        }
    }
}

function startSearchStatusPolling(observedActive = false) {
    searchStatusPollGeneration += 1;
    const generation = searchStatusPollGeneration;
    searchWasObservedActive = searchWasObservedActive || observedActive;
    if (searchStatusPollTimer !== null) {
        clearInterval(searchStatusPollTimer);
    }
    searchStatusPollTimer = setInterval(() => void pollSearchStatus(generation), 3000);
    void pollSearchStatus(generation);
}

let searchTitlePlanGeneration = 0;
let searchTitlePlanTimer = null;

function scheduleSearchTitlePlan() {
    searchTitlePlanGeneration += 1;
    clearTimeout(searchTitlePlanTimer);
    const output = document.getElementById("search-title-plan");
    if (output) output.textContent = "Checking title alternatives…";
    searchTitlePlanTimer = setTimeout(() => void updateSearchTitlePlan(), 200);
}

function usesTitleAlternatives() {
    return !!document.getElementById("s-title-alternatives")?.checked;
}

async function updateSearchTitlePlan() {
    const generation = ++searchTitlePlanGeneration;
    const keywords = sKeywords.value.trim();
    const titleAlternatives = usesTitleAlternatives();
    const location = sLocation?.value?.trim() || "";
    const searchScope = document.getElementById("s-search-scope")?.checked ? "title_and_duties" : "title";
    const expandMetro = !!document.getElementById("s-expand-metro")?.checked;
    const remoteOnly = !!document.getElementById("s-remote-only")?.checked;
    const output = document.getElementById("search-title-plan");
    const planBody = { keywords, title_alternatives: titleAlternatives };
    if (searchScope !== "title") planBody.search_scope = searchScope;
    if (expandMetro) {
        planBody.expand_metro = true;
        if (location) planBody.location = location;
    }
    if (remoteOnly) planBody.remote_only = true;
    try {
        const response = await fetch(`${API_URL}/api/jobs/search/plan`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify(planBody)
        });
        const plan = await response.json();
        const currentScope = document.getElementById("s-search-scope")?.checked ? "title_and_duties" : "title";
        const currentMetro = !!document.getElementById("s-expand-metro")?.checked;
        const currentRemote = !!document.getElementById("s-remote-only")?.checked;
        const currentLocation = sLocation?.value?.trim() || "";
        if (generation !== searchTitlePlanGeneration
                || keywords !== sKeywords.value.trim()
                || titleAlternatives !== usesTitleAlternatives()
                || location !== currentLocation
                || searchScope !== currentScope
                || expandMetro !== currentMetro
                || remoteOnly !== currentRemote) {
            return false;
        }
        if (!response.ok) {
            const detail = Array.isArray(plan.detail) ? plan.detail[0]?.msg : plan.detail;
            if (output) output.textContent = detail || "Check the title alternatives and try again.";
            return false;
        }
        if (plan.mode === "invalid") {
            if (output) output.textContent = "Enter a job title within 120 characters.";
            return false;
        }
        const expandedLocations = Array.isArray(plan.expanded_locations) ? plan.expanded_locations : [];
        const metroText = plan.expand_metro && expandedLocations.length
            ? ` Metro locations (${expandedLocations.length}): ${expandedLocations.join(", ")}.`
            : "";
        const scopeText = plan.search_scope === "title_and_duties"
            ? " Scope: titles and affirmative job duties."
            : "";
        const remoteText = plan.remote_only ? " Filter: remote only." : "";
        if (output) output.textContent = plan.mode === "resume_suggested"
            ? (plan.titles.length
                ? `Resume-suggested role filter: ${plan.titles.join(" OR ")}. Posting titles must match before AI scoring.${plan.software_alias ? " Software Engineer and Software Developer also match each other." : ""}${metroText}${scopeText}${remoteText}`
                : `Resume-suggested titles will be prepared when the search starts and shown in its result. Posting titles must match before AI scoring.${metroText}${scopeText}${remoteText}`)
            : `Search title alternatives: ${plan.titles.join(" OR ")}. ${metroText ? metroText.trim() : "Geography is unchanged."}${plan.software_alias ? " Software Engineer and Software Developer also match each other." : ""}${scopeText}${remoteText}`;
        return true;
    } catch (_) {
        if (generation === searchTitlePlanGeneration && output) output.textContent = "Title preview is unavailable. Try again before searching.";
        return false;
    }
}

// Search for jobs
async function searchJobs(e) {
    e.preventDefault();
    clearTimeout(searchTitlePlanTimer);
    if (!await updateSearchTitlePlan()) return;
    
    const keywords = sKeywords.value.trim();
    const location = sLocation.value.trim();
    const searchScope = document.getElementById("s-search-scope")?.checked ? "title_and_duties" : "title";
    const expandMetro = !!document.getElementById("s-expand-metro")?.checked;
    const remoteOnly = !!document.getElementById("s-remote-only")?.checked;
    
    const logMsg = keywords 
        ? `Searching for '${keywords}' ${location ? 'in ' + location : ''}...`
        : `Analyzing resume to suggest keywords and searching jobs...`;
    
    const operation = showCancellableLoading(
        t("search.loading.title"),
        t("search.loading.subtitle"),
        { kind: "search", enqueuePending: true }
    );
    logActivity("Job Search Started", logMsg, "info");
    
    try {
        const res = await fetch(`${API_URL}/api/jobs/search`, {
            method: "POST",
            headers: operationHeaders(operation, { "Content-Type": "application/json" }),
            body: JSON.stringify({
                keywords,
                title_alternatives: usesTitleAlternatives(),
                location,
                search_scope: searchScope,
                expand_metro: expandMetro,
                remote_only: remoteOnly,
                save_search: !!saveSearchCheckbox?.checked,
                saved_search_name: savedSearchName?.value.trim() || null,
                saved_search_id: Number(savedSearchSelect?.value) || null,
                schedule_frequency: savedSearchFrequency?.value || "none"
            })
        });
        const result = await res.json();
        if (activeLoadingOperation !== operation) return;
        operation.enqueuePending = false;
        
        if (result.cancelled) {
            hideLoading();
            logActivity("Job Search Stopped", result.message || "Search stopped.", "warning");
        } else if (result.success) {
            // The enqueue response makes the original UUID safe to cancel.
            // Preserve an early Stop without targeting another active run.
            if (operation.stopRequested) await sendStopRequest(operation);
            if (activeLoadingOperation !== operation) return;
            if (saveSearchCheckbox?.checked) await loadSavedSearches();
            await checkDueSavedSearches();
            startSearchStatusPolling(true);
        } else if (result.active) {
            // This is another already-active run, not the submitted UUID.
            // Require a fresh Stop for that run rather than transferring intent.
            operation.stopRequested = false;
            operation.stopRequestSent = false;
            operation.cancelUrl = `${API_URL}/api/jobs/search/cancel`;
            stopLoadingBtn.disabled = false;
            stopLoadingBtn.replaceChildren(
                createElement("i", "fa-solid fa-stop"),
                document.createTextNode(` ${t("common.stop")}`)
            );
            startSearchStatusPolling(true);
        } else {
            hideLoading();
            alert(result.message || result.error || t("search.failed"));
        }
    } catch (err) {
        if (activeLoadingOperation !== operation) return;
        hideLoading();
        console.error(err);
        logActivity("Search Failed", "An error occurred initiating the browser search crawl.", "error");
    }
}

function renderProviderAlerts(searchResult) {
    if (typeof renderZeroResultRecovery === "function") {
        renderZeroResultRecovery(searchResult);
    }
    if (!providerAlerts) return;
    providerAlerts.replaceChildren();
    const alerts = searchResult?.provider_alerts || [];
    const completionMessage = searchResult?.error || searchResult?.message;
    if (!alerts.length && !completionMessage && !searchResult?.role_filter?.titles?.length) {
        providerAlerts.hidden = true;
        return;
    }
    providerAlerts.hidden = false;
    const informationalCodes = new Set(["stale_postings", "partial_results"]);
    const needsAttention = alerts.some(alert => !informationalCodes.has(alert.code));
    const header = createElement("div", "provider-alerts-header");
    header.appendChild(createElement("strong", "", searchResult?.success === false
        ? "Search could not complete"
        : (needsAttention ? "Some job sources may need attention" : "Search notes")));
    const actions = createElement("div", "provider-alert-actions");
    const reviewButton = createActionButton("Review history", "fa-solid fa-clock-rotate-left", "btn btn-secondary btn-sm", showSourceDiagnostics);
    const dismissButton = createActionButton("", "fa-solid fa-xmark", "provider-alert-dismiss", dismissProviderAlerts, "Dismiss this source notice");
    dismissButton.setAttribute("aria-label", "Dismiss this source notice");
    actions.append(reviewButton, dismissButton);
    header.appendChild(actions);
    providerAlerts.appendChild(header);
    if (completionMessage) providerAlerts.appendChild(createElement("p", "", completionMessage));
    const roleFilter = searchResult?.role_filter;
    if (roleFilter && Array.isArray(roleFilter.titles) && roleFilter.titles.length) {
        const metroInfo = roleFilter.expand_metro && Array.isArray(roleFilter.expanded_locations) && roleFilter.expanded_locations.length
            ? ` Metro locations: ${roleFilter.expanded_locations.join(", ")}.`
            : "";
        const scopeInfo = roleFilter.search_scope === "title_and_duties"
            ? " Scope included job duties."
            : "";
        providerAlerts.appendChild(createElement("p", "search-role-filter",
            `${roleFilter.mode === "resume_suggested" ? "Resume-suggested" : "Manual"} role filter used: ${roleFilter.titles.join(" OR ")}. Posting titles were checked before AI scoring.${metroInfo}${scopeInfo}`));
    }
    const counts = searchResult?.counts;
    const validCount = value => Number.isInteger(value) && value >= 0 && value <= 100000;
    if (counts && validCount(counts.discovered)) {
        const summary = createElement("p", "search-result-summary");
        const parts = [`${counts.discovered} candidate jobs found`];
        if (validCount(counts.scored) && validCount(counts.meeting_minimum)
                && validCount(searchResult.minimum_match_score) && searchResult.minimum_match_score <= 100) {
            parts.push(`${counts.scored} scored`);
            parts.push(`${counts.meeting_minimum} met the minimum match (${searchResult.minimum_match_score}%)`);
        } else {
            parts.push("minimum-match counts unavailable for this search");
        }
        if (validCount(counts.saved)) parts.push(`${counts.saved} new jobs saved`);
        summary.textContent = `${parts.join("; ")}.${searchResult.partial || searchResult.success === false ? " Counts reflect only completed work; some results may be missing." : ""}`;
        providerAlerts.appendChild(summary);
    }
    const coverageTotals = searchResult?.source_coverage?.totals;
    if (coverageTotals && validCount(coverageTotals.active_providers)) {
        const covParts = [
            `${coverageTotals.active_providers} active source groups`,
            `${Number(coverageTotals.pages_read || 0)} pages read`
        ];
        if (validCount(coverageTotals.dedup_merged) && coverageTotals.dedup_merged > 0) {
            covParts.push(`${coverageTotals.dedup_merged} cross-source duplicates merged`);
        }
        if (validCount(coverageTotals.deterministic_scored) && coverageTotals.deterministic_scored > 0) {
            covParts.push(`${coverageTotals.deterministic_scored} scored offline`);
        }
        providerAlerts.appendChild(createElement("p", "search-source-coverage", `Coverage: ${covParts.join("; ")}.`));
    }
    const sources = searchResult?.source_counts;
    if (sources) {
        const parts = [];
        if (validCount(sources.confirmed_empty) && sources.confirmed_empty > 0) {
            parts.push(`${sources.confirmed_empty} source checks completed with no matching results`);
        }
        if (validCount(sources.failed) && sources.failed > 0) {
            parts.push(`${sources.failed} source checks failed`);
        }
        if (validCount(sources.unusable) && sources.unusable > 0) {
            parts.push(`${sources.unusable} unusable response attempts (may overlap failed checks)`);
        }
        if (validCount(sources.limited) && sources.limited > 0) {
            parts.push(`${sources.limited} provider groups reached limits; coverage was incomplete`);
        }
        if (parts.length) providerAlerts.appendChild(createElement("p", "search-source-summary", `${parts.join("; ")}.`));
    }
    const list = createElement("ul", "margin-top-sm");
    alerts.forEach(alert => list.appendChild(createElement("li", "", alert.message)));
    providerAlerts.appendChild(list);
}

function dismissProviderAlerts() {
    providerAlerts.hidden = true;
    if (openSourceDiagnosticsBtn) openSourceDiagnosticsBtn.focus();
}

const DIAGNOSTIC_CODE_LABELS = {
    url_format_drift: "Job URL format changed",
    content_format_drift: "Posting data format changed",
    access_challenge: "Automated reading blocked",
    provider_error: "Provider request error",
    stale_postings: "Stale postings skipped",
    partial_results: "Partial search results",
    search_review: "Role filter and rejection review"
};

const DIAGNOSTIC_COUNTER_LABELS = {
    raw_candidates: "Raw candidates",
    valid_discovered: "Valid posting URLs",
    new_candidates: "New candidates",
    accepted: "Accepted postings",
    rejected: "Rejected postings",
    skipped_active: "Already active",
    skipped_archived: "Already archived",
    skipped_suppressed: "Previously deleted",
    api_fallbacks: "API fallbacks",
    source_attempts: "Source requests",
    source_failures: "Unrecovered source failures",
    source_unusable: "Unusable source responses",
    source_empty: "Confirmed empty source responses",
    source_fallbacks: "Search source fallbacks",
    stale: "Stale postings",
    format_drift: "Format mismatches",
    access_challenge: "Access challenges",
    embedded_content: "Protected frames",
    provider_error: "Provider errors",
    oversized_responses: "Oversized responses",
    candidate_limit_hits: "Candidate limits reached",
    managed_page_limits: "Shared search pages at the 10-result limit",
    timeouts: "Timeouts",
    search_errors: "Search errors",
    candidate_budget_exhausted: "Run limit reached",
    catalog_page_limits: "Employer page limits",
    catalog_request_limits: "Employer request or time limits",
    catalog_term_limits: "Employer search term limits"
};

function renderZeroResultRecovery(searchResult) {
    if (!zeroResultRecovery) return;
    zeroResultRecovery.replaceChildren();
    if (!searchResult || searchResult.cancelled) {
        zeroResultRecovery.hidden = true;
        return;
    }
    const zro = searchResult.zero_result_outcome;
    const zroType = String(zro?.classification || zro?.outcome || "").toLowerCase();
    const savedRaw = searchResult.counts?.saved ?? searchResult.jobs_added;
    const hasSavedCount = savedRaw !== undefined && savedRaw !== null;
    const savedCount = hasSavedCount ? Number(savedRaw) : null;
    const isZeroOutcome = ["sparse_market", "filter_excluded", "source_error"].includes(zroType)
        || searchResult.outcome === "no_results"
        || searchResult.outcome === "no_new_matches"
        || (savedCount === 0 && searchResult.success !== false);
    if (!isZeroOutcome) {
        zeroResultRecovery.hidden = true;
        return;
    }

    const headings = {
        sparse_market: "Sparse market or narrow local inventory",
        filter_excluded: "Postings were excluded by search filters",
        source_error: "Job sources encountered errors during search"
    };
    const defaultReasons = {
        sparse_market: "Sources responded normally, but few or no active openings matched this market and query.",
        filter_excluded: "Postings were discovered, but role title or location filters excluded them before scoring.",
        source_error: "Configured job sources failed or returned unusable responses."
    };

    const header = createElement("div", "zero-result-recovery-header");
    const titleWrap = createElement("div");
    titleWrap.appendChild(createElement("strong", "", headings[zroType] || "No new matching postings were saved"));
    titleWrap.appendChild(createElement("p", "margin-top-sm", String(zro?.reason_summary || defaultReasons[zroType] || "Try widening your search geography, enabling duty matching, configuring optional sources, or importing a specific posting URL.")));
    header.appendChild(titleWrap);
    zeroResultRecovery.appendChild(header);

    const metrics = zro?.metrics;
    if (metrics && typeof metrics === "object") {
        const parts = [];
        if (Number.isFinite(Number(metrics.discovered))) parts.push(`Discovered: ${Number(metrics.discovered)}`);
        if (Number.isFinite(Number(metrics.role_excluded)) && Number(metrics.role_excluded) > 0) parts.push(`Role excluded: ${Number(metrics.role_excluded)}`);
        if (Number.isFinite(Number(metrics.location_excluded)) && Number(metrics.location_excluded) > 0) parts.push(`Location excluded: ${Number(metrics.location_excluded)}`);
        if (Number.isFinite(Number(metrics.source_failures)) && Number(metrics.source_failures) > 0) parts.push(`Source failures: ${Number(metrics.source_failures)}`);
        if (parts.length) {
            zeroResultRecovery.appendChild(createElement("p", "zero-result-recovery-metrics", parts.join(" · ")));
        }
    }

    const actions = createElement("div", "zero-result-recovery-actions");
    const expandBtn = createActionButton("Expand metro area", "fa-solid fa-map-location-dot", "btn btn-secondary btn-sm", () => {
        const checkbox = document.getElementById("s-expand-metro");
        if (checkbox) checkbox.checked = true;
        void updateSearchTitlePlan();
        expandBtn.setAttribute("aria-pressed", "true");
        announce("Metro area expansion enabled. Review the updated search preview and run Search & Analyze.");
        document.getElementById("search-jobs-btn")?.focus();
    });
    const dutiesBtn = createActionButton("Include job duties", "fa-solid fa-file-lines", "btn btn-secondary btn-sm", () => {
        const checkbox = document.getElementById("s-search-scope");
        if (checkbox) checkbox.checked = true;
        void updateSearchTitlePlan();
        dutiesBtn.setAttribute("aria-pressed", "true");
        announce("Job duties search scope enabled. Review the updated search preview and run Search & Analyze.");
        document.getElementById("search-jobs-btn")?.focus();
    });
    const sourcesBtn = createActionButton("Configure optional sources", "fa-solid fa-layer-group", "btn btn-secondary btn-sm", () => {
        openSourceCoverageModal();
    });
    const importBtn = createActionButton("Add Job by URL", "fa-solid fa-link", "btn btn-primary btn-sm", () => {
        showJobImportModal();
    });
    actions.append(expandBtn, dutiesBtn, sourcesBtn, importBtn);
    zeroResultRecovery.appendChild(actions);
    zeroResultRecovery.hidden = false;
}

async function refreshSourceCoverageSummary() {
    if (!sourceCoverageSummaryBadge) return;
    try {
        const response = await fetch(`${API_URL}/api/sources/status`, { cache: "no-store" });
        if (!response.ok) return;
        const sources = await response.json();
        if (!Array.isArray(sources)) return;
        const activeCount = sources.filter(src => src.enabled && src.configured).length;
        sourceCoverageSummaryBadge.textContent = `${activeCount} active`;
        sourceCoverageSummaryBadge.hidden = false;
    } catch {
        // Never disrupt startup if status endpoint is temporarily unavailable.
    }
}

async function openSourceCoverageModal() {
    if (!sourceCoverageModal) return;
    if (sourceCoverageLoading) {
        sourceCoverageLoading.hidden = false;
        sourceCoverageLoading.textContent = "Loading source status...";
    }
    if (sourceCoverageStatusList) sourceCoverageStatusList.replaceChildren();
    if (searchSecretsSaveStatus) {
        searchSecretsSaveStatus.className = "form-help provider-secret-save-status";
        searchSecretsSaveStatus.textContent = "Enter a credential only when adding or replacing a source key.";
    }
    openAccessibleModal(sourceCoverageModal, document.getElementById("close-source-coverage-modal"));
    try {
        await loadSourceCoverageStatus();
    } catch (error) {
        if (sourceCoverageLoading) {
            sourceCoverageLoading.hidden = false;
            sourceCoverageLoading.textContent = error.message || "Could not load source coverage status.";
        }
    }
}

function hideSourceCoverageModal() {
    closeAccessibleModal(sourceCoverageModal);
}

async function loadSourceCoverageStatus() {
    const response = await fetch(`${API_URL}/api/sources/status`, { cache: "no-store" });
    const sources = await response.json();
    if (!response.ok || !Array.isArray(sources)) {
        throw new Error(sources?.detail || "Could not load source coverage status.");
    }
    if (sourceCoverageLoading) sourceCoverageLoading.hidden = true;
    if (sourceCoverageStatusList) sourceCoverageStatusList.replaceChildren();

    const activeCount = sources.filter(src => src.enabled && src.configured).length;
    if (sourceCoverageSummaryBadge) {
        sourceCoverageSummaryBadge.textContent = `${activeCount} active`;
        sourceCoverageSummaryBadge.hidden = false;
    }

    const byId = new Map(sources.map(src => [src.id, src]));
    const setStatusBadge = (elId, configured, optionalOnly = false) => {
        const el = document.getElementById(elId);
        if (!el) return;
        el.className = `secret-key-status ${configured ? "configured" : (optionalOnly ? "checking" : "missing")}`;
        el.textContent = configured ? "Saved" : (optionalOnly ? "Optional" : "Not saved");
    };
    setStatusBadge("sc-usajobs-status", !!byId.get("usajobs")?.configured);
    setStatusBadge("sc-adzuna-status", !!byId.get("adzuna")?.configured);
    setStatusBadge("sc-serpapi-status", !!byId.get("serpapi")?.configured);
    setStatusBadge("sc-brave-status", !!byId.get("brave")?.configured);
    const museEnv = Array.isArray(byId.get("public_feeds")?.setup_env_vars) && byId.get("public_feeds").setup_env_vars.includes("THEMUSE_API_KEY");
    if (document.getElementById("sc-themuse-status") && museEnv && document.getElementById("sc-themuse-status").textContent === "Checking…") {
        document.getElementById("sc-themuse-status").textContent = "Optional";
    }

    const categoryLabels = {
        free_ats: "Built-in Free ATS",
        free_public: "Built-in Free Feeds",
        free_public_sector: "Built-in Public Sector",
        optional_keyed: "Optional Keyed Source",
        opt_in: "Opt-in Source"
    };

    sources.forEach(src => {
        if (!sourceCoverageStatusList) return;
        const card = createElement("article", "source-coverage-item");
        const header = createElement("div", "source-coverage-item-header");
        const titleBox = createElement("div");
        titleBox.appendChild(createElement("strong", "", String(src.label || src.id)));
        titleBox.appendChild(createElement("span", "source-coverage-category", categoryLabels[src.category] || String(src.category || "")));

        const isReady = !!src.enabled && !!src.configured;
        const statusText = isReady
            ? "Active"
            : (src.requires_credentials && !src.configured ? "Key needed" : (src.enabled ? "Ready" : "Disabled"));
        const statusVariant = isReady ? "configured" : (src.requires_credentials ? "missing" : "unavailable");
        header.append(titleBox, createElement("span", `secret-key-status ${statusVariant}`, statusText));
        card.appendChild(header);

        if (src.notes) {
            card.appendChild(createElement("p", "form-help", String(src.notes)));
        }
        const metaRow = createElement("div", "source-coverage-meta");
        if (Array.isArray(src.setup_env_vars) && src.setup_env_vars.length) {
            metaRow.appendChild(createElement("span", "source-env-vars", `Env: ${src.setup_env_vars.join(", ")}`));
        }
        const parsedSetup = safeHttpUrl(src.setup_url);
        if (parsedSetup) {
            const link = createElement("a", "credential-management-link", "Source / API docs");
            link.href = parsedSetup.href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            link.referrerPolicy = "no-referrer";
            metaRow.appendChild(link);
        }
        if (metaRow.childElementCount) card.appendChild(metaRow);
        sourceCoverageStatusList.appendChild(card);
    });
}

function updateSearchSecretSaveAvailability() {
    if (!saveSearchSecretsBtn || !searchProviderSecretsForm) return;
    const hasValue = Array.from(searchProviderSecretsForm.querySelectorAll("input"))
        .some(input => !input.disabled && input.value.trim());
    saveSearchSecretsBtn.disabled = !hasValue;
}

async function saveSearchProviderSecrets(event) {
    event.preventDefault();
    if (!searchProviderSecretsForm) return;
    const payload = {};
    const fields = [
        ["sc-usajobs-api-key", "usajobs_api_key"],
        ["sc-usajobs-user-agent", "usajobs_user_agent"],
        ["sc-adzuna-app-id", "adzuna_app_id"],
        ["sc-adzuna-app-key", "adzuna_app_key"],
        ["sc-serpapi-api-key", "serpapi_api_key"],
        ["sc-brave-api-key", "brave_search_api_key"],
        ["sc-themuse-api-key", "themuse_api_key"]
    ];
    fields.forEach(([elId, key]) => {
        const val = document.getElementById(elId)?.value.trim();
        if (val) payload[key] = val;
    });
    if (!Object.keys(payload).length) return;

    if (saveSearchSecretsBtn) saveSearchSecretsBtn.disabled = true;
    if (searchSecretsSaveStatus) {
        searchSecretsSaveStatus.className = "form-help provider-secret-save-status";
        searchSecretsSaveStatus.textContent = "Saving search credentials securely…";
    }
    try {
        const response = await fetch(`${API_URL}/api/sources/secrets`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not update search credentials.");
        fields.forEach(([elId]) => {
            const input = document.getElementById(elId);
            if (input) input.value = "";
        });
        if (result.themuse_api_key_configured && document.getElementById("sc-themuse-status")) {
            const museStatus = document.getElementById("sc-themuse-status");
            museStatus.className = "secret-key-status configured";
            museStatus.textContent = "Saved";
        }
        await loadSourceCoverageStatus();
        if (searchSecretsSaveStatus) {
            searchSecretsSaveStatus.className = "form-help provider-secret-save-status success";
            searchSecretsSaveStatus.textContent = "Search credentials saved securely. Entered values were cleared from this page.";
        }
        logActivity("Search Source Credentials Updated", "Optional search source credentials were saved without exposing their values.", "success");
    } catch (error) {
        updateSearchSecretSaveAvailability();
        if (searchSecretsSaveStatus) {
            searchSecretsSaveStatus.className = "form-help provider-secret-save-status error";
            searchSecretsSaveStatus.textContent = error.message || "Could not update search credentials.";
        }
    }
}

async function refreshSourceDiagnosticCount() {
    try {
        const response = await fetch(`${API_URL}/api/source-diagnostics?limit=1`);
        if (!response.ok) return;
        const result = await response.json();
        sourceDiagnosticsCount.textContent = String(result.count || 0);
        sourceDiagnosticsCount.hidden = result.count === 0;
    } catch {
        // Diagnostic history must never interfere with the primary workflow.
    }
}

async function showSourceDiagnostics() {
    sourceDiagnosticsEmpty.hidden = false;
    sourceDiagnosticsEmpty.textContent = "Loading source diagnostic history...";
    sourceDiagnosticsList.replaceChildren();
    openAccessibleModal(sourceDiagnosticsModal, document.getElementById("close-source-diagnostics-modal"));
    try {
        await loadSourceDiagnostics();
    } catch (error) {
        sourceDiagnosticsEmpty.hidden = false;
        sourceDiagnosticsEmpty.textContent = error.message || "Source diagnostic history could not be loaded.";
    }
}

function hideSourceDiagnostics() {
    closeAccessibleModal(sourceDiagnosticsModal);
}

function hideMaintainerReport() {
    closeAccessibleModal(maintainerReportModal);
    maintainerReportStatus.textContent = "";
    openGithubReportBtn.hidden = true;
    openGithubReportBtn.removeAttribute("href");
}

async function showMaintainerReport() {
    prepareMaintainerReportBtn.disabled = true;
    let canReport = true;
    try {
        const response = await fetch(`${API_URL}/api/source-diagnostics/maintainer-report`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "The maintainer report could not be prepared.");
        canReport = Boolean(result.can_report);
        if (!canReport) {
            alert("No source diagnostics needing maintainer attention are available to report.");
            return;
        }

        const report = result.report || {};
        const eventCount = Number(report.reportable_event_count || 0);
        const repeatedCount = Number(report.repeated_group_count || 0);
        maintainerReportSummary.textContent = `${eventCount} reportable event${eventCount === 1 ? "" : "s"} across ${report.diagnostic_groups?.length || 0} provider/code group${report.diagnostic_groups?.length === 1 ? "" : "s"}; ${repeatedCount} repeated.`;
        maintainerReportPreview.value = String(result.markdown || "");
        maintainerReportStatus.textContent = "Review every line before choosing how to share it.";

        const issueUrl = new URL("https://github.com/jhunterjActual/job-applier/issues/new");
        issueUrl.searchParams.set("title", String(result.issue_title || "[Source diagnostics] CareerTrellis provider report"));
        issueUrl.searchParams.set("body", maintainerReportPreview.value);
        openGithubReportBtn.href = issueUrl.toString();
        openGithubReportBtn.hidden = false;
        prepareMaintainerReportBtn.disabled = false;
        prepareMaintainerReportBtn.focus({ preventScroll: true });
        openAccessibleModal(maintainerReportModal, maintainerReportPreview);
    } catch (error) {
        alert(error.message || "The maintainer report could not be prepared.");
    } finally {
        prepareMaintainerReportBtn.disabled = !canReport;
    }
}

async function copyMaintainerReport() {
    const report = maintainerReportPreview.value;
    if (!report) return;
    try {
        if (!navigator.clipboard?.writeText) throw new Error("Clipboard access is unavailable.");
        await navigator.clipboard.writeText(report);
        maintainerReportStatus.textContent = "Report copied. Nothing was sent to a maintainer.";
        announce("Maintainer report copied.");
    } catch {
        maintainerReportStatus.textContent = "The report could not be copied automatically. Select the preview text and copy it manually.";
    }
}

async function loadSourceDiagnostics() {
    const response = await fetch(`${API_URL}/api/source-diagnostics?limit=100`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Source diagnostic history could not be loaded.");

    sourceDiagnosticsList.replaceChildren();
    sourceDiagnosticsEmpty.hidden = result.items.length > 0;
    sourceDiagnosticsEmpty.textContent = "No source diagnostics have been recorded.";
    clearSourceDiagnosticsBtn.disabled = result.count === 0;
    exportSourceDiagnosticsBtn.hidden = result.count === 0;
    prepareMaintainerReportBtn.disabled = !result.items.some(item => item.level === "attention");
    sourceDiagnosticsCount.textContent = String(result.count || 0);
    sourceDiagnosticsCount.hidden = result.count === 0;

    result.items.forEach(item => {
        const row = createElement("li", "source-diagnostic-item");
        const header = createElement("div", "source-diagnostic-item-header");
        const identity = createElement("div");
        identity.appendChild(createElement("strong", "", `${String(item.provider).toUpperCase()} — ${DIAGNOSTIC_CODE_LABELS[item.code] || "Source notice"}`));
        const timestamp = createElement("time", "", new Date(item.recorded_at).toLocaleString());
        timestamp.dateTime = item.recorded_at;
        identity.appendChild(timestamp);
        header.append(identity, createElement("span", `diagnostic-level ${item.level}`, item.level === "attention" ? "Needs attention" : "Note"));
        row.appendChild(header);

        const details = createElement("details", "diagnostic-counters");
        details.appendChild(createElement("summary", "", "Aggregate counters"));
        const counters = createElement("dl");
        Object.entries(DIAGNOSTIC_COUNTER_LABELS).forEach(([key, label]) => {
            const value = Number(item.counters?.[key] || 0);
            if (value === 0 && !["raw_candidates", "valid_discovered", "new_candidates", "accepted", "rejected"].includes(key)) return;
            counters.append(createElement("dt", "", label), createElement("dd", "", String(value)));
        });
        details.appendChild(counters);
        row.appendChild(details);
        if (item.search_review?.role_filter?.titles?.length) {
            row.appendChild(createElement("p", "", `Role filter used: ${item.search_review.role_filter.titles.join(" OR ")}. Export JSON includes bounded rejected-title samples and reasons.`));
        }
        sourceDiagnosticsList.appendChild(row);
    });
}

async function clearSourceDiagnostics() {
    if (!confirm("Clear all local source diagnostic history? This does not affect saved jobs or searches.")) return;
    const response = await fetch(`${API_URL}/api/source-diagnostics`, { method: "DELETE" });
    const result = await response.json();
    if (!response.ok) {
        alert(result.detail || "Source diagnostic history could not be cleared.");
        return;
    }
    await loadSourceDiagnostics();
}

// Trigger AI Resume Tailoring
async function tailorResumeForJob(jobId) {
    const operation = showCancellableLoading(
        t("materials.tailoring.title"),
        t("materials.tailoring.subtitle"),
        { kind: "tailor" }
    );
    startTailorStatusPolling(operation);
    logActivity("Tailoring Started", `Generating custom resume for Job ID #${jobId}...`, "magic");
    
    try {
        const res = await fetch(`${API_URL}/api/jobs/${jobId}/tailor`, {
            method: "POST",
            headers: operationHeaders(operation)
        });
        const rawText = await res.text();
        let result = null;
        if (rawText) {
            try {
                result = JSON.parse(rawText);
            } catch {
                result = null;
            }
        }
        const fallbackErrorMsg = res.status === 504
            ? "The server timed out while tailoring materials (HTTP 504). Try again."
            : (res.ok
                ? "The server returned an unreadable tailoring response."
                : `The server returned HTTP ${res.status} while tailoring materials.`);
        
        if (result?.cancelled) {
            finishTailorProgress(
                operation,
                "cancelled",
                result.message || "Tailoring stopped before previously saved materials changed."
            );
            hideLoading();
            logActivity("Tailoring Stopped", result.message, "warning");
            alert(result.message);
        } else if (res.ok && result?.success) {
            const outcome = result.outcome === "completed_with_review"
                ? "completed_with_review"
                : "completed";
            const warningMsg = result.resume_warning || result.warning || result.headquarters_warning;
            const statusMsg = result.resume_warning
                ? "Tailored materials generated. Resume PDF length requires review."
                : (result.headquarters_warning
                    ? "Tailored materials are ready with a headquarters item to review."
                    : "Tailored materials are ready.");
            finishTailorProgress(
                operation,
                outcome,
                outcome === "completed_with_review" ? statusMsg : "Tailored materials are ready."
            );
            hideLoading();
            logActivity("Tailoring Complete", `Resume and Cover Letter customized.`, "success");
            if (result.resume_warning) {
                logActivity("Resume PDF Length Needs Review", result.resume_warning, "warning");
                alert(result.resume_warning);
            }
            if (result.headquarters_warning) {
                logActivity("Headquarters Address Needs Review", result.headquarters_warning, "warning");
                alert(result.headquarters_warning);
            }
            
            // Reload job table
            await loadJobs();
            
            // Show review materials
            viewTailoredMaterials(jobId);
        } else {
            const errorMsg = result?.detail || result?.error || result?.message || fallbackErrorMsg || "Unknown error";
            finishTailorProgress(
                operation,
                "failed",
                errorMsg
            );
            hideLoading();
            logActivity("Tailoring Failed", errorMsg, "error");
            alert("Tailoring failed: " + errorMsg);
        }
    } catch (e) {
        const errorMsg = e?.message || "Tailoring could not be completed.";
        finishTailorProgress(
            operation,
            "failed",
            errorMsg
        );
        hideLoading();
        console.error(e);
        logActivity("Tailoring Failed", errorMsg, "error");
        alert(errorMsg);
    } finally {
        stopTailorStatusPolling(operation);
    }
}

// View tailored resume & cover letter details
async function viewTailoredMaterials(jobId) {
    showLoading(t("materials.fetching.title"), t("materials.fetching.subtitle"));
    
    try {
        const res = await fetch(`${API_URL}/api/jobs/${jobId}/tailored`);
        const result = await res.json();
        
        if (result.success) {
            hideLoading();
            selectedMaterialsJobId = jobId;
            
            const resumeText = result.tailored_resume || "This material was generated before editable source retention was enabled. Regenerate the tailored materials to edit the resume text.";
            showTailorModal(resumeText, result.cover_letter, jobId);
        } else {
            hideLoading();
            alert(result.message || t("materials.load.failed"));
        }
    } catch (e) {
        hideLoading();
        console.error(e);
    }
}

async function saveTailoredMaterials() {
    if (!selectedMaterialsJobId) return;
    const tailoredResume = tailoredResumeDisplay.value.trim();
    const coverLetter = coverLetterDisplay.value.trim();
    if (!tailoredResume || !coverLetter) {
        alert(t("materials.required"));
        return;
    }
    clearMaterialsActionStatus();
    const operation = showCancellableLoading(t("materials.saving.title"), t("materials.saving.subtitle"));
    try {
        const response = await fetch(`${API_URL}/api/jobs/${selectedMaterialsJobId}/tailored`, {
            method: "PATCH",
            headers: operationHeaders(operation, { "Content-Type": "application/json" }),
            body: JSON.stringify({ tailored_resume: tailoredResume, cover_letter: coverLetter })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || t("materials.save.failed"));
        hideLoading();
        if (result.cancelled) {
            logActivity("PDF Regeneration Stopped", result.message, "warning");
            alert(result.message);
            return;
        }
        tailoredResumeSnapshot = tailoredResumeDisplay.value;
        coverLetterSnapshot = coverLetterDisplay.value;
        if (result.warning || result.resume_warning) {
            const warningText = result.resume_warning || result.warning;
            logActivity("Materials Saved With Review", warningText, "warning");
            alert(`${t("materials.save.success")}\n\nNotice: ${warningText}`);
        } else {
            logActivity("Materials Saved", `Resume PDF regenerated at ${result.pdf_page_count} page(s).`, "success");
            alert(t("materials.save.success"));
        }
    } catch (error) {
        hideLoading();
        alert(error.message);
    }
}

function updateInterviewPrepMeta() {
    if (!interviewPrepContent) return;
    const length = interviewPrepContent.value.length;
    interviewPrepCharacterCount.textContent = `${length.toLocaleString()} / 40,000`;
    if (interviewPrepJobId && interviewPrepContent.value !== interviewPrepSnapshot) {
        interviewPrepSaveStatus.textContent = "Unsaved changes";
    }
}

async function openInterviewPreparation(jobId) {
    try {
        const response = await fetch(`${API_URL}/api/jobs/${jobId}/interview-prep`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not load interview preparation.");
        interviewPrepJobId = Number(jobId);
        interviewPrepCompany = String(result.company || "Employer");
        interviewPrepPosition = String(result.position || "Role");
        interviewPrepJobLabel.textContent = `${interviewPrepCompany} — ${interviewPrepPosition}`;
        interviewPrepContent.value = String(result.content || "");
        interviewPrepSnapshot = interviewPrepContent.value;
        interviewPrepSaveStatus.textContent = result.has_saved_content
            ? `Saved locally${result.updated_at ? ` · ${String(result.updated_at).replace("T", " ")}` : ""}`
            : "Local starter — not yet saved";
        updateInterviewPrepMeta();
        openAccessibleModal(interviewPrepModal, interviewPrepContent);
        window.setTimeout(() => {
            interviewPrepContent.setSelectionRange(0, 0);
            interviewPrepContent.scrollTop = 0;
            interviewPrepBody.scrollTop = 0;
        }, 0);
    } catch (error) {
        alert(error.message);
    }
}

function requestCloseInterviewPrep() {
    if (!interviewPrepModal.classList.contains("active")) return;
    if (interviewPrepContent.value !== interviewPrepSnapshot
        && !confirm("Close without saving your interview-preparation changes?")) return;
    closeAccessibleModal(interviewPrepModal);
    interviewPrepJobId = null;
    interviewPrepSnapshot = "";
}

async function saveInterviewPreparation() {
    if (!interviewPrepJobId) return;
    const content = interviewPrepContent.value.trim();
    if (!content) {
        alert("Interview preparation cannot be empty.");
        return;
    }
    saveInterviewPrepBtn.disabled = true;
    interviewPrepSaveStatus.textContent = "Saving locally…";
    try {
        const response = await fetch(`${API_URL}/api/jobs/${interviewPrepJobId}/interview-prep`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not save interview preparation.");
        interviewPrepContent.value = result.content;
        interviewPrepSnapshot = result.content;
        interviewPrepSaveStatus.textContent = `Saved locally · ${String(result.updated_at || "").replace("T", " ")}`;
        updateInterviewPrepMeta();
        await loadLogs();
        logActivity("Interview Preparation Saved", "Editable interview notes were saved locally.", "success");
    } catch (error) {
        interviewPrepSaveStatus.textContent = "Save failed";
        alert(error.message);
    } finally {
        saveInterviewPrepBtn.disabled = false;
    }
}

async function generateInterviewPreparation() {
    if (!interviewPrepJobId) return;
    if (interviewPrepContent.value !== interviewPrepSnapshot
        && !confirm("Generate a new plan and replace the unsaved edits currently shown?")) return;
    if (!confirm("Generate an interview plan using the selected AI provider and the saved job, match analysis, reviewed tailored-resume text, and application notes?")) return;
    const operation = showCancellableLoading(
        "Preparing for the Interview...",
        "Creating grounded research prompts, likely questions, STAR-story planning, and a practical checklist."
    );
    try {
        const response = await fetch(`${API_URL}/api/jobs/${interviewPrepJobId}/interview-prep/generate`, {
            method: "POST",
            headers: operationHeaders(operation)
        });
        const result = await response.json();
        hideLoading();
        if (!response.ok) throw new Error(result.detail || "Could not generate interview preparation.");
        if (result.cancelled) {
            logActivity("Interview Preparation Stopped", result.message, "warning");
            alert(result.message);
            return;
        }
        interviewPrepContent.value = result.content;
        interviewPrepSnapshot = result.content;
        interviewPrepSaveStatus.textContent = `AI-assisted draft saved locally · ${String(result.updated_at || "").replace("T", " ")}`;
        updateInterviewPrepMeta();
        await loadLogs();
        logActivity("Interview Preparation Generated", "A grounded, editable interview plan was saved locally.", "success");
    } catch (error) {
        hideLoading();
        alert(error.message);
    }
}

function safeInterviewPrepFilename() {
    const base = `${interviewPrepCompany} - ${interviewPrepPosition} - interview prep`
        .replace(/[<>:"/\\|?*\x00-\x1F]/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 140);
    return `${base || "interview-preparation"}.txt`;
}

function downloadInterviewPreparation() {
    const content = interviewPrepContent.value.trim();
    if (!content) return;
    const url = URL.createObjectURL(new Blob([`${content}\n`], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = safeInterviewPrepFilename();
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function finishInterviewPrepPrint() {
    document.body.classList.remove("printing-interview-prep");
    interviewPrepPrint.setAttribute("aria-hidden", "true");
}

function printInterviewPreparation() {
    const content = interviewPrepContent.value.trim();
    if (!content) return;
    const firstHeading = /^#\s+(.+?)\r?\n+/.exec(content);
    interviewPrepPrintTitle.textContent = firstHeading
        ? firstHeading[1]
        : `Interview Preparation — ${interviewPrepPosition} at ${interviewPrepCompany}`;
    interviewPrepPrintContent.textContent = firstHeading
        ? content.slice(firstHeading[0].length).trimStart()
        : content;
    interviewPrepPrint.setAttribute("aria-hidden", "false");
    document.body.classList.add("printing-interview-prep");
    window.print();
}

const ENGAGEMENT_TYPE_LABELS = {
    recruiter: "Recruiter",
    hiring_manager: "Hiring manager",
    referral: "Referral",
    networking: "Networking",
    assessment: "Assessment"
};

const ENGAGEMENT_STATUS_LABELS = {
    planned: "Planned",
    contacted: "Contacted",
    waiting: "Waiting",
    scheduled: "Scheduled",
    completed: "Completed",
    closed: "Closed"
};

function resetEngagementForm() {
    engagementForm.reset();
    engagementId.value = "";
    engagementFormTitle.textContent = "Add a person or step";
    engagementFormStatus.textContent = "";
    cancelEngagementEditBtn.hidden = true;
    engagementBody.scrollTop = 0;
}

function hideEngagementTracker() {
    closeAccessibleModal(engagementModal);
    engagementJobId = null;
    engagementRecords = [];
    resetEngagementForm();
}

function engagementDetail(label, value) {
    const item = createElement("div", "engagement-detail");
    item.append(
        createElement("span", "engagement-detail-label", label),
        createElement("span", "", value)
    );
    return item;
}

function renderEngagementRecords() {
    engagementList.textContent = "";
    engagementCount.textContent = String(engagementRecords.length);
    engagementEmpty.hidden = engagementRecords.length > 0;

    engagementRecords.forEach(record => {
        const card = createElement("article", "engagement-card");
        const header = createElement("div", "engagement-card-header");
        const heading = createElement("div");
        heading.appendChild(createElement("h4", "", String(record.name || "Untitled record")));
        if (record.organization) {
            heading.appendChild(createElement("p", "text-muted", String(record.organization)));
        }
        const badges = createElement("div", "engagement-badges");
        badges.append(
            createElement("span", "engagement-type-badge", ENGAGEMENT_TYPE_LABELS[record.engagement_type] || "Other"),
            createElement("span", `engagement-status-badge status-${record.status}`, ENGAGEMENT_STATUS_LABELS[record.status] || "Unknown")
        );
        header.append(heading, badges);
        card.appendChild(header);

        const details = createElement("div", "engagement-details");
        if (record.contact_details) details.appendChild(engagementDetail("Contact / reference", String(record.contact_details)));
        if (record.activity_on) details.appendChild(engagementDetail("Activity", formatDisplayDate(record.activity_on)));
        if (record.next_action_on) details.appendChild(engagementDetail("Next action", formatDisplayDate(record.next_action_on)));
        if (details.childElementCount) card.appendChild(details);
        if (record.notes) card.appendChild(createElement("p", "engagement-notes", String(record.notes)));

        const actions = createElement("div", "engagement-card-actions");
        actions.append(
            createActionButton("Edit", "fa-solid fa-pen", "btn btn-secondary btn-sm", () => beginEngagementEdit(record.id), `Edit ${record.name}`),
            createActionButton("Delete", "fa-solid fa-trash", "btn btn-danger btn-sm", () => removeEngagementRecord(record.id), `Delete ${record.name}`)
        );
        card.appendChild(actions);
        engagementList.appendChild(card);
    });
}

async function loadEngagementRecords() {
    if (!engagementJobId) return;
    const response = await fetch(`${API_URL}/api/jobs/${engagementJobId}/engagements`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Could not load people and application steps.");
    engagementJobLabel.textContent = `${result.company || "Employer"} — ${result.position || "Role"}`;
    engagementRecords = Array.isArray(result.engagements) ? result.engagements : [];
    renderEngagementRecords();
}

async function openEngagementTracker(jobId) {
    engagementJobId = Number(jobId);
    engagementJobLabel.textContent = "Loading local records…";
    engagementList.textContent = "";
    engagementEmpty.hidden = true;
    resetEngagementForm();
    openAccessibleModal(engagementModal, engagementName);
    try {
        await loadEngagementRecords();
    } catch (error) {
        hideEngagementTracker();
        alert(error.message);
        logActivity("Tracking Records Unavailable", error.message, "error");
    }
}

function beginEngagementEdit(recordId) {
    const record = engagementRecords.find(item => Number(item.id) === Number(recordId));
    if (!record) return;
    engagementId.value = String(record.id);
    engagementType.value = record.engagement_type || "recruiter";
    engagementName.value = record.name || "";
    engagementOrganization.value = record.organization || "";
    engagementContact.value = record.contact_details || "";
    engagementStatus.value = record.status || "planned";
    engagementActivityOn.value = record.activity_on || "";
    engagementNextActionOn.value = record.next_action_on || "";
    engagementNotes.value = record.notes || "";
    engagementFormTitle.textContent = "Edit person or step";
    engagementFormStatus.textContent = "Editing a saved local record";
    cancelEngagementEditBtn.hidden = false;
    engagementName.focus();
    engagementBody.scrollTop = 0;
}

async function saveEngagementRecord(event) {
    event.preventDefault();
    if (!engagementJobId) return;
    const recordId = engagementId.value;
    const payload = {
        engagement_type: engagementType.value,
        name: engagementName.value.trim(),
        organization: engagementOrganization.value.trim(),
        contact_details: engagementContact.value.trim(),
        status: engagementStatus.value,
        activity_on: engagementActivityOn.value || null,
        next_action_on: engagementNextActionOn.value || null,
        notes: engagementNotes.value.trim()
    };
    const endpoint = recordId
        ? `${API_URL}/api/jobs/${engagementJobId}/engagements/${recordId}`
        : `${API_URL}/api/jobs/${engagementJobId}/engagements`;
    engagementFormStatus.textContent = "Saving locally…";
    try {
        const response = await fetch(endpoint, {
            method: recordId ? "PUT" : "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not save this record.");
        resetEngagementForm();
        engagementFormStatus.textContent = "Saved locally";
        await loadEngagementRecords();
        await loadLogs();
        logActivity("Application Tracking Updated", "A local relationship or application-step record was saved.", "success");
    } catch (error) {
        engagementFormStatus.textContent = error.message;
        logActivity("Application Tracking Save Failed", error.message, "error");
    }
}

async function removeEngagementRecord(recordId) {
    if (!engagementJobId) return;
    const record = engagementRecords.find(item => Number(item.id) === Number(recordId));
    if (!record || !confirm(`Delete the local record for "${record.name}"?`)) return;
    try {
        const response = await fetch(`${API_URL}/api/jobs/${engagementJobId}/engagements/${recordId}`, {method: "DELETE"});
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Could not delete this record.");
        if (engagementId.value === String(recordId)) resetEngagementForm();
        await loadEngagementRecords();
        await loadLogs();
        logActivity("Application Tracking Updated", "A local relationship or application-step record was deleted.", "success");
    } catch (error) {
        alert(error.message);
        logActivity("Application Tracking Delete Failed", error.message, "error");
    }
}

// Load generated materials and manually maintained application history.
async function loadLogs() {
    try {
        const res = await fetch(`${API_URL}/api/applications`);
        const logs = await res.json();
        
        logsTableBody.replaceChildren();
        
        if (!logs || logs.length === 0) {
            renderEmptyTableState(
                logsTableBody,
                7,
                "fa-solid fa-paper-plane",
                "No application materials yet. Tailor a job from the Search & Match tab."
            );
            if (applicationResultsStatus) applicationResultsStatus.textContent = "No application records found.";
            return;
        }
        
        logs.forEach(log => {
            const tr = createElement("tr");
            const dateStr = log.date_applied || "Pending";
            const companyCell = createElement("td");
            companyCell.appendChild(createElement("strong", "", String(log.company || "Unknown company")));
            tr.append(companyCell, createElement("td", "", String(log.position || "Untitled role")), createElement("td", "", dateStr));

            const hqCell = createElement("td");
            hqCell.append(createElement("i", "fa-solid fa-location-dot text-muted"), document.createTextNode(` ${log.us_hq || "Unknown"}`));
            if (log.headquarters_attribution) {
                const attribution = createElement("small", "headquarters-attribution");
                if (log.headquarters_source === "openstreetmap") {
                    const link = createElement("a", "", log.headquarters_attribution);
                    link.href = "https://www.openstreetmap.org/copyright";
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    attribution.appendChild(link);
                } else {
                    attribution.textContent = log.headquarters_attribution;
                    if (log.headquarters_source === "google") {
                        attribution.classList.add("google-maps-attribution");
                        attribution.setAttribute("translate", "no");
                    }
                }
                hqCell.appendChild(attribution);
            }
            tr.appendChild(hqCell);
            const statusCell = createElement("td");
            const statusClass = ["applied", "interview", "offer"].includes(log.status) ? "badge-applied" : "badge-tailored";
            statusCell.appendChild(createElement("span", `badge ${statusClass}`, String(log.status || "unknown").replaceAll("_", " ")));
            tr.appendChild(statusCell);

            const fileCell = createElement("td");
            if (log.resume_download_available && log.job_id) {
                const fileActions = createElement("div", "file-actions");
                const resumeLink = createElement("a", "btn btn-secondary btn-sm");
                resumeLink.href = `${API_URL}/api/jobs/${log.job_id}/materials/resume`;
                resumeLink.download = "";
                resumeLink.append(createElement("i", "fa-solid fa-file-pdf"), document.createTextNode(" Resume PDF"));
                fileActions.appendChild(resumeLink);
                const resumeDocxLink = createElement("a", "btn btn-secondary btn-sm");
                resumeDocxLink.href = `${API_URL}/api/jobs/${log.job_id}/materials/resume.docx`;
                resumeDocxLink.download = "";
                resumeDocxLink.append(createElement("i", "fa-solid fa-file-word"), document.createTextNode(" Accessible DOCX"));
                fileActions.appendChild(resumeDocxLink);
                if (log.cover_letter_download_available) {
                    const coverLetterPdfLink = createElement("a", "btn btn-secondary btn-sm");
                    coverLetterPdfLink.href = `${API_URL}/api/jobs/${log.job_id}/materials/cover-letter.pdf`;
                    coverLetterPdfLink.download = "";
                    coverLetterPdfLink.append(createElement("i", "fa-solid fa-file-pdf"), document.createTextNode(" Cover Letter PDF"));
                    fileActions.appendChild(coverLetterPdfLink);
                    const coverLetterLink = createElement("a", "btn btn-secondary btn-sm");
                    coverLetterLink.href = `${API_URL}/api/jobs/${log.job_id}/materials/cover-letter`;
                    coverLetterLink.download = "";
                    coverLetterLink.append(createElement("i", "fa-solid fa-file-lines"), document.createTextNode(" Cover Letter TXT"));
                    fileActions.appendChild(coverLetterLink);
                }
                fileCell.appendChild(fileActions);
            } else {
                fileCell.appendChild(createElement("span", "text-muted", "No generated resume"));
            }
            tr.appendChild(fileCell);

            const prepCell = createElement("td");
            if (log.job_id) {
                const prepActions = createElement("div", "file-actions");
                const prepLabel = log.interview_prep_available ? "Open Prep" : "Interview Prep";
                prepActions.appendChild(createActionButton(
                    prepLabel,
                    "fa-solid fa-comments",
                    "btn btn-secondary btn-sm",
                    () => openInterviewPreparation(log.job_id),
                    "Open editable interview preparation"
                ));
                const engagementTotal = Number(log.engagement_count || 0);
                prepActions.appendChild(createActionButton(
                    engagementTotal ? `People & Steps (${engagementTotal})` : "People & Steps",
                    "fa-solid fa-user-group",
                    "btn btn-secondary btn-sm",
                    () => openEngagementTracker(log.job_id),
                    "Track recruiters, hiring managers, referrals, networking, and assessments"
                ));
                prepCell.appendChild(prepActions);
            } else {
                prepCell.appendChild(createElement("span", "text-muted", "Unavailable"));
            }
            tr.appendChild(prepCell);
            
            logsTableBody.appendChild(tr);
        });
        if (applicationResultsStatus) {
            applicationResultsStatus.textContent = `${logs.length} application record${logs.length === 1 ? "" : "s"} shown.`;
        }
    } catch (e) {
        console.error(e);
        if (applicationResultsStatus) applicationResultsStatus.textContent = "Application records could not be loaded.";
        logActivity("Error Loading Logs", "Could not query application logs database.", "error");
    }
}

const APPLICATION_INSIGHT_DIMENSION_LABELS = {
    source: "Job source",
    role: "Role",
    location: "Location",
    resume: "Resume version",
    method: "Application method"
};

function formatInsightRate(value) {
    const number = Number(value || 0);
    return `${Number.isInteger(number) ? number : number.toFixed(1)}%`;
}

function setInsightValue(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = String(value);
}

function renderApplicationInsights() {
    if (!applicationInsightsBody) return;
    const dimension = applicationInsightsDimension?.value || "source";
    const dimensionLabel = APPLICATION_INSIGHT_DIMENSION_LABELS[dimension] || "Group";
    if (applicationInsightsGroupHeading) applicationInsightsGroupHeading.textContent = dimensionLabel;
    applicationInsightsBody.replaceChildren();

    const groups = applicationInsights?.groups?.[dimension] || [];
    if (!groups.length) {
        const row = createElement("tr");
        const cell = createElement("td", "table-empty-state compact");
        cell.colSpan = 7;
        cell.appendChild(createElement("p", "", "Confirm an application to begin measuring outcomes."));
        row.appendChild(cell);
        applicationInsightsBody.appendChild(row);
        return;
    }

    groups.forEach(group => {
        const row = createElement("tr");
        row.appendChild(createElement("td", "", String(group.label || "Unknown")));
        row.appendChild(createElement("td", "", String(group.applications || 0)));
        row.appendChild(createElement("td", "", String(group.responses || 0)));
        row.appendChild(createElement("td", "", String(group.interviews || 0)));
        row.appendChild(createElement("td", "", String(group.offers || 0)));
        row.appendChild(createElement("td", "", String(group.rejections || 0)));
        row.appendChild(createElement("td", "insights-rate", formatInsightRate(group.response_rate)));
        applicationInsightsBody.appendChild(row);
    });
}

async function loadApplicationInsights() {
    if (!applicationInsightsBody) return;
    try {
        const response = await fetch(`${API_URL}/api/application-insights`);
        if (!response.ok) throw new Error(`Application insights returned HTTP ${response.status}`);
        applicationInsights = await response.json();
        const summary = applicationInsights.summary || {};
        setInsightValue("insight-applications", summary.applications || 0);
        setInsightValue("insight-responses", summary.responses || 0);
        setInsightValue("insight-interviews", summary.interviews || 0);
        setInsightValue("insight-offers", summary.offers || 0);
        setInsightValue("insight-rejections", summary.rejections || 0);
        setInsightValue("insight-response-rate", formatInsightRate(summary.response_rate));
        if (applicationInsightsNote) {
            const average = summary.average_response_days;
            applicationInsightsNote.textContent = average === null || average === undefined
                ? "Treat percentages from small samples as directional, not predictive. Response timing appears after a recorded employer outcome."
                : `Average recorded response time: ${average} day${Number(average) === 1 ? "" : "s"}. Treat small samples as directional, not predictive.`;
        }
        renderApplicationInsights();
    } catch (error) {
        applicationInsights = null;
        ["insight-applications", "insight-responses", "insight-interviews", "insight-offers", "insight-rejections", "insight-response-rate"]
            .forEach(id => setInsightValue(id, "—"));
        renderApplicationInsights();
        if (applicationInsightsNote) {
            applicationInsightsNote.textContent = "Application effectiveness insights are temporarily unavailable.";
        }
        console.error("Error loading application insights", error);
    }
}

// Update Overview Stats cards
async function updateDashboardStats() {
    try {
        const resJobs = await fetch(`${API_URL}/api/jobs`);
        const jobs = await resJobs.json();
        
        const resApps = await fetch(`${API_URL}/api/applications`);
        const logs = await resApps.json();
        
        if (jobs && logs) {
            const totalMatched = jobs.length;
            const totalTailored = jobs.filter(j => ["tailored", "form_filled", "submitted", "applied"].includes(j.status)).length;
            const totalApplied = logs.filter(l => ["applied", "interview", "offer", "rejected", "withdrawn", "closed"].includes(l.status)).length;
            
            document.getElementById("stat-found").innerText = totalMatched;
            document.getElementById("stat-tailored").innerText = totalTailored;
            document.getElementById("stat-applied").innerText = totalApplied;
        }
    } catch (err) {
        console.error("Error updating stats", err);
    }
    await loadApplicationInsights();
}
