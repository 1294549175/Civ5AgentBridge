-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Domestic.lua
-- 职责：CAB_TaskExecutor 内政与回合阻塞写执行域（横向拆分域 4/6）。
--       承载科技研究（SetResearchTech）、社会政策与意识形态信条采纳
--       （AdoptPolicyOrBranch，含 1 级信条 l1Count < 7 槽位守卫），以及 WP-C
--       万神殿（FoundPantheon）、创教/强教/改革（FoundOrEnhanceReligion）、
--       自动信仰购买偏好（SetFaithPurchasePreference）、意识形态首立/革命
--       （ChooseIdeology）、自由/信仰/玛雅伟人（ChooseFreeGreatPerson）与
--       考古发掘抉择（ChooseArchaeologyAction），并向核心注册对应异步结算处理器。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Domestic.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local debugLog = Core.debugLog
local isInteger = Core.isInteger
local isUnitAlive = Core.isUnitAlive
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local resolveGameInfoEntry = Core.resolveGameInfoEntry
local isGameOptionEnabled = Core.isGameOptionEnabled
local safeCallBool = Core.safeCallBool

-- 函数：isResearchApplied(pPlayer, baselineContext)
-- 做什么：判定 SET_RESEARCH 科研/免费科技指令是否已在真实引擎中落地。
-- 为什么：Network.SendResearch 经 C++ NetMessage 队列跨帧落地；免费科技以 HasTech 或
--         免费科技计数递减作为完成信号，常规研究以 GetCurrentResearch() == techId 为完成信号。
-- 输入：pPlayer、baselineContext。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isResearchApplied(pPlayer, baselineContext)
    if pPlayer == nil or type(baselineContext) ~= "table" or not isInteger(baselineContext.techId) then
        return false
    end
    local techId = baselineContext.techId
    if baselineContext.isFreeTech == true then
        local teamId = pPlayer:GetTeam()
        local pTeam = (Teams ~= nil and teamId ~= nil and teamId >= 0) and Teams[teamId] or nil
        local pTeamTechs = (pTeam ~= nil and pTeam.GetTeamTechs ~= nil) and pTeam:GetTeamTechs() or nil
        if pTeamTechs ~= nil and pTeamTechs.HasTech ~= nil then
            local okHas, hasNow = pcall(pTeamTechs.HasTech, pTeamTechs, techId)
            if okHas and hasNow == true then
                return true
            end
        end
        local freeBefore = (type(baselineContext.freeTechsBefore) == "number")
            and baselineContext.freeTechsBefore or 0
        local freeNow = (pPlayer.GetNumFreeTechs ~= nil and pPlayer:GetNumFreeTechs()) or freeBefore
        return freeNow < freeBefore
    end
    local currNow = (pPlayer.GetCurrentResearch ~= nil and pPlayer:GetCurrentResearch()) or -1
    return currNow == techId
end

-- -----------------------------------------------------------------------------
-- 函数：isPolicyAdoptionApplied(pPlayer, baselineContext)
-- 做什么：判定 ADOPT_POLICY 开启分支或采纳政策/信条指令是否已在真实引擎中落地。
-- 为什么：Network.SendUpdatePolicies 经 C++ NetMessage 队列跨帧生效，分支核验
--         IsPolicyBranchUnlocked，政策/信条核验 HasPolicy。
-- 输入：pPlayer、baselineContext。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isPolicyAdoptionApplied(pPlayer, baselineContext)
    if pPlayer == nil or type(baselineContext) ~= "table" or not isInteger(baselineContext.targetId) then
        return false
    end
    local targetId = baselineContext.targetId
    if baselineContext.targetCategory == "BRANCH" then
        if pPlayer.IsPolicyBranchUnlocked ~= nil then
            local okU, resU = pcall(pPlayer.IsPolicyBranchUnlocked, pPlayer, targetId)
            return okU and resU == true
        end
        return false
    end
    if pPlayer.HasPolicy ~= nil then
        local okP, resP = pcall(pPlayer.HasPolicy, pPlayer, targetId)
        return okP and resP == true
    end
    return false
end


-- 为什么：
--   1. 严格落实 E-01（活动回合与消息队列门控）与 E-02（前置校验失败零写入）；
--   2. 严格参照官方 TechPopup.lua:53, 122-136 与 TechTree.lua:442：免费科技时传
--      iDiscover = GetNumFreeTechs() 并额外校验 CanResearchForFree；
--   3. Network.SendResearch 经 C++ NetMessage 跨帧落地，纳入 0.10s 短延迟结算精准回读。
-- 输入：activePlayerID (int)、techKeyOrId (string | int，如 "TECH_POTTERY" 或 0)。
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.SetResearchTech(activePlayerID, techKeyOrId)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer, _, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    if isGameOptionEnabled("GAMEOPTION_NO_SCIENCE") then
        return false, "Science is disabled by game options (GAMEOPTION_NO_SCIENCE)", nil
    end

    -- 2. 解析科技数据库条目（支持 Type 字符串或整数 ID）
    local techId, techType = resolveGameInfoEntry(GameInfo and GameInfo.Technologies, techKeyOrId)
    if techId == nil or techType == nil then
        return false, "Unknown technology identifier: " .. tostring(techKeyOrId), nil
    end
    local techRow = GameInfo.Technologies[techId]

    -- 3. 拦截已研究非 Repeat 科技，并执行引擎 CanResearch / CanResearchForFree 前置校验
    local pTeamTechs = (pActiveTeam.GetTeamTechs ~= nil) and pActiveTeam:GetTeamTechs() or nil
    if pTeamTechs ~= nil and pTeamTechs.HasTech ~= nil then
        local okHas, hasTech = pcall(pTeamTechs.HasTech, pTeamTechs, techId)
        if okHas and hasTech == true and techRow.Repeat ~= true then
            return false, "Technology is already researched: " .. techType, nil
        end
    end

    if pPlayer.CanResearch == nil then
        return false, "Player:CanResearch is unavailable", nil
    end
    local okCan, canRes = pcall(pPlayer.CanResearch, pPlayer, techId)
    if not (okCan and canRes == true) then
        return false, "Player cannot research technology (prerequisites unmet): " .. techType, nil
    end

    local freeTechsBefore = (pPlayer.GetNumFreeTechs ~= nil and pPlayer:GetNumFreeTechs()) or 0
    local isFreeTech = (freeTechsBefore > 0)
    if isFreeTech and pPlayer.CanResearchForFree ~= nil then
        local okFree, canFree = pcall(pPlayer.CanResearchForFree, pPlayer, techId)
        if not (okFree and canFree == true) then
            return false, "Player cannot choose free technology: " .. techType, nil
        end
    end

    if Network == nil or Network.SendResearch == nil then
        return false, "Network.SendResearch is unavailable", nil
    end

    -- 4. 下发原生 Network.SendResearch(eTech, iDiscover, -1, false) 并返回短延迟异步结算基线
    local currentResearchBefore = (pPlayer.GetCurrentResearch ~= nil and pPlayer:GetCurrentResearch()) or -1
    Network.SendResearch(techId, freeTechsBefore, -1, false)

    debugLog(
        "SetResearchTech dispatched tech=" .. techType
            .. " id=" .. tostring(techId)
            .. " freeTechs=" .. tostring(freeTechsBefore)
    )

    local baselineContext = {
        settlementKind = "SET_RESEARCH",
        activePlayerID = activePlayerID,
        actionType = "SET_RESEARCH_TECH",
        techId = techId,
        techType = techType,
        isFreeTech = isFreeTech,
        freeTechsBefore = freeTechsBefore,
        currentResearchBefore = currentResearchBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.AdoptPolicyOrBranch(activePlayerID, targetCategory, keyOrId)  [E11]
-- 做什么：校验并开启社会政策分支（"BRANCH"）或采纳具体社会政策/意识形态信条（"POLICY"），
--         下发 Network.SendUpdatePolicies 并返回 ADOPT_POLICY 短延迟异步结算基线，
--         解除 ENDTURN_BLOCKING_POLICY / ENDTURN_BLOCKING_FREE_POLICY。
-- 为什么：
--   1. 严格落实 E-01 / E-02，拦截无城、禁用政策、已拥有、被互斥封锁、自动开/关门政策
--      以及需走 SendIdeologyChoice 的意识形态分支；
--   2. 严格参照官方 SocialPolicyPopup.lua:155, 349, 1206, 1232：开启分支使用
--      CanUnlockPolicyBranch(branchID) + SendUpdatePolicies(id, false, true)，采纳政策/信条
--      使用 CanAdoptPolicy / GetAvailableTenets + SendUpdatePolicies(id, true, true)。
-- 输入：
--   activePlayerID (int)               - 当前人类玩家 ID
--   targetCategory ("BRANCH"|"POLICY") - 目标类别（nil 默认 "POLICY"）
--   keyOrId (string | int)             - 分支或政策的 Type 字符串或整数 ID
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.AdoptPolicyOrBranch(activePlayerID, targetCategory, keyOrId)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer, _, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    if isGameOptionEnabled("GAMEOPTION_NO_POLICIES") then
        return false, "Social policies are disabled by game options (GAMEOPTION_NO_POLICIES)", nil
    end

    local numCities = (pPlayer.GetNumCities ~= nil and pPlayer:GetNumCities()) or 0
    if numCities <= 0 then
        return false, "Player must own at least one city to adopt policies", nil
    end

    local category = (targetCategory == nil) and "POLICY" or targetCategory
    if category ~= "BRANCH" and category ~= "POLICY" then
        return false, "Unsupported targetCategory: " .. tostring(targetCategory), nil
    end

    local cultureBefore = (pPlayer.GetJONSCulture ~= nil and pPlayer:GetJONSCulture()) or 0
    local nextCostBefore = (pPlayer.GetNextPolicyCost ~= nil and pPlayer:GetNextPolicyCost()) or 0
    local freePoliciesBefore = (pPlayer.GetNumFreePolicies ~= nil and pPlayer:GetNumFreePolicies()) or 0
    local freeTenetsBefore = (pPlayer.GetNumFreeTenets ~= nil and pPlayer:GetNumFreeTenets()) or 0

    local targetId = nil
    local targetType = nil
    local isPolicyFlag = (category == "POLICY")

    if category == "BRANCH" then
        targetId, targetType = resolveGameInfoEntry(GameInfo and GameInfo.PolicyBranchTypes, keyOrId)
        if targetId == nil or targetType == nil then
            return false, "Unknown policy branch identifier: " .. tostring(keyOrId), nil
        end
        local branchRow = GameInfo.PolicyBranchTypes[targetId]
        if branchRow.PurchaseByLevel == true then
            return false,
                "Ideology branch cannot be unlocked via AdoptPolicyOrBranch (requires SendIdeologyChoice): " .. targetType,
                nil
        end
        if branchRow.LockedWithoutReligion == true and isGameOptionEnabled("GAMEOPTION_NO_RELIGION") then
            return false, "Policy branch is locked because religion is disabled: " .. targetType, nil
        end
        if pPlayer.IsPolicyBranchUnlocked ~= nil and pPlayer:IsPolicyBranchUnlocked(targetId) == true then
            return false, "Policy branch is already unlocked: " .. targetType, nil
        end
        if pPlayer.IsPolicyBranchBlocked ~= nil and pPlayer:IsPolicyBranchBlocked(targetId) == true then
            return false, "Policy branch is blocked by another branch: " .. targetType, nil
        end
        if pPlayer.CanUnlockPolicyBranch == nil then
            return false, "Player:CanUnlockPolicyBranch is unavailable", nil
        end
        local okUnlock, canUnlock = pcall(pPlayer.CanUnlockPolicyBranch, pPlayer, targetId)
        if not (okUnlock and canUnlock == true) then
            local eraPrereq = branchRow.EraPrereq
            if type(eraPrereq) == "string" and eraPrereq ~= ""
                and GameInfoTypes ~= nil and type(GameInfoTypes[eraPrereq]) == "number"
                and pActiveTeam.GetCurrentEra ~= nil
                and (pActiveTeam:GetCurrentEra() or 0) < GameInfoTypes[eraPrereq]
            then
                return false,
                    "Policy branch requires era " .. eraPrereq .. ": " .. targetType,
                    nil
            end
            if freePoliciesBefore <= 0 and cultureBefore < nextCostBefore then
                return false,
                    string.format(
                        "Insufficient culture to unlock policy branch %s: need %d, have %d",
                        targetType, nextCostBefore, cultureBefore
                    ),
                    nil
            end
            return false, "Player cannot unlock policy branch: " .. targetType, nil
        end
    else
        targetId, targetType = resolveGameInfoEntry(GameInfo and GameInfo.Policies, keyOrId)
        if targetId == nil or targetType == nil then
            return false, "Unknown policy identifier: " .. tostring(keyOrId), nil
        end
        local policyRow = GameInfo.Policies[targetId]
        if type(policyRow.PolicyBranchType) ~= "string" or policyRow.PolicyBranchType == "" then
            return false, "Automatic opener/finisher policy cannot be adopted directly: " .. targetType, nil
        end
        if pPlayer.HasPolicy ~= nil and pPlayer:HasPolicy(targetId) == true then
            return false, "Policy is already adopted: " .. targetType, nil
        end
        if pPlayer.IsPolicyBlocked ~= nil and pPlayer:IsPolicyBlocked(targetId) == true then
            return false, "Policy is blocked: " .. targetType, nil
        end

        local branchRow = (GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil)
            and GameInfo.PolicyBranchTypes[policyRow.PolicyBranchType] or nil
        local isTenet = (branchRow ~= nil and branchRow.PurchaseByLevel == true)

        if isTenet then
            local ideologyId = (pPlayer.GetLateGamePolicyTree ~= nil and pPlayer:GetLateGamePolicyTree()) or -1
            if ideologyId ~= branchRow.ID then
                return false, "Tenet does not belong to player's active ideology: " .. targetType, nil
            end
            if freePoliciesBefore <= 0 and freeTenetsBefore <= 0 and cultureBefore < nextCostBefore then
                return false,
                    string.format(
                        "Insufficient culture/free tenets to adopt tenet %s: need %d, have %d",
                        targetType, nextCostBefore, cultureBefore
                    ),
                    nil
            end
            local tenetLvl = (isInteger(policyRow.Level) and policyRow.Level >= 1 and policyRow.Level <= 3)
                and policyRow.Level or 1
            local tenetAllowed = false
            if pPlayer.GetAvailableTenets ~= nil then
                local okList, list = pcall(pPlayer.GetAvailableTenets, pPlayer, tenetLvl)
                if okList and type(list) == "table" then
                    for _, tid in ipairs(list) do
                        if tid == targetId then
                            tenetAllowed = true
                            break
                        end
                    end
                end
            elseif pPlayer.CanAdoptPolicy ~= nil then
                local okCan, canRes = pcall(pPlayer.CanAdoptPolicy, pPlayer, targetId)
                tenetAllowed = (okCan and canRes == true)
            end
            if not tenetAllowed then
                return false, "Ideology tenet is not currently available for adoption: " .. targetType, nil
            end
            if pPlayer.GetTenet ~= nil then
                if tenetLvl == 1 then
                    local l1Count = 0
                    for idx = 1, 7 do
                        local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyId, 1, idx)
                        if okT and type(tid) == "number" and tid >= 0 then
                            l1Count = l1Count + 1
                        end
                    end
                    if l1Count >= 7 then
                        return false, "No open ideology tenet slot at level 1: " .. targetType, nil
                    end
                elseif tenetLvl >= 2 then
                    local prevLvl = tenetLvl - 1
                    local prevMax = (prevLvl == 1) and 7 or 4
                    local curMax = (tenetLvl == 2) and 4 or 3
                    local prevCnt, curCnt = 0, 0
                    for idx = 1, prevMax do
                        local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyId, prevLvl, idx)
                        if okT and type(tid) == "number" and tid >= 0 then
                            prevCnt = prevCnt + 1
                        end
                    end
                    for idx = 1, curMax do
                        local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyId, tenetLvl, idx)
                        if okT and type(tid) == "number" and tid >= 0 then
                            curCnt = curCnt + 1
                        end
                    end
                    if curCnt >= curMax or prevCnt < curCnt + 2 then
                        return false, "No open ideology tenet slot at level " .. tostring(tenetLvl) .. ": " .. targetType, nil
                    end
                end
            end
        else
            if pPlayer.CanAdoptPolicy == nil then
                return false, "Player:CanAdoptPolicy is unavailable", nil
            end
            local okAdopt, canAdopt = pcall(pPlayer.CanAdoptPolicy, pPlayer, targetId)
            if not (okAdopt and canAdopt == true) then
                local okIgnore, canIgnore = pcall(pPlayer.CanAdoptPolicy, pPlayer, targetId, true)
                if okIgnore and canIgnore == true and freePoliciesBefore <= 0 and cultureBefore < nextCostBefore then
                    return false,
                        string.format(
                            "Insufficient culture to adopt policy %s: need %d, have %d",
                            targetType, nextCostBefore, cultureBefore
                        ),
                        nil
                end
                return false, "Player cannot adopt policy (prerequisites or branch unmet): " .. targetType, nil
            end
        end
    end

    if Network == nil or Network.SendUpdatePolicies == nil then
        return false, "Network.SendUpdatePolicies is unavailable", nil
    end

    -- 2. 下发原生 Network.SendUpdatePolicies(targetId, isPolicyFlag, true) 并返回短延迟结算基线
    Network.SendUpdatePolicies(targetId, isPolicyFlag, true)

    debugLog(
        "AdoptPolicyOrBranch dispatched category=" .. category
            .. " target=" .. targetType
            .. " id=" .. tostring(targetId)
    )

    local baselineContext = {
        settlementKind = "ADOPT_POLICY",
        activePlayerID = activePlayerID,
        actionType = "ADOPT_POLICY",
        targetCategory = category,
        targetId = targetId,
        targetType = targetType,
        cultureBefore = cultureBefore,
        freePoliciesBefore = freePoliciesBefore,
        freeTenetsBefore = freeTenetsBefore,
        nextCostBefore = nextCostBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.PromoteUnit(activePlayerID, unitID, promotionKeyOrId)  [E12]

-- -----------------------------------------------------------------------------
-- 向核心结算注册表注册 SET_RESEARCH 与 ADOPT_POLICY 处理器
-- -----------------------------------------------------------------------------
Core.RegisterSettlementHandler("SET_RESEARCH", {
    isBusy = function(pPlayer, baselineContext)
        return not isResearchApplied(pPlayer, baselineContext)
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local applied = isResearchApplied(pPlayer, baselineContext)
        local currId = (pPlayer ~= nil and pPlayer.GetCurrentResearch ~= nil and pPlayer:GetCurrentResearch()) or -1
        local currType = nil
        if type(currId) == "number" and currId >= 0 and GameInfo ~= nil and GameInfo.Technologies ~= nil then
            local currRow = GameInfo.Technologies[currId]
            if currRow ~= nil and currRow.Type ~= nil and currRow.Type ~= "" then
                currType = currRow.Type
            end
        end
        local freeBefore = (type(baselineContext.freeTechsBefore) == "number")
            and baselineContext.freeTechsBefore or 0
        local freeAfter = (pPlayer ~= nil and pPlayer.GetNumFreeTechs ~= nil and pPlayer:GetNumFreeTechs())
            or freeBefore
        local turnsLeft = 0
        if pPlayer ~= nil and pPlayer.GetResearchTurnsLeft ~= nil and isInteger(baselineContext.techId)
            and baselineContext.isFreeTech ~= true
        then
            local okT, tVal = pcall(pPlayer.GetResearchTurnsLeft, pPlayer, baselineContext.techId, true)
            if okT and type(tVal) == "number" then
                turnsLeft = tVal
            end
        end

        local errorReason = nil
        if not applied then
            if timedOut then
                errorReason = "Research selection did not apply before settlement timeout"
            else
                errorReason = "Research selection did not apply"
            end
        end

        return {
            __is_object = true,
            executed = applied,
            error_reason = errorReason,
            tech_id = baselineContext.techId,
            tech_type = baselineContext.techType,
            is_free_tech = (baselineContext.isFreeTech == true),
            current_research_id = (type(currId) == "number" and currId >= 0) and currId or nil,
            current_research_type = currType,
            free_techs_before = freeBefore,
            free_techs_after = freeAfter,
            turns_left = turnsLeft,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("ADOPT_POLICY", {
    isBusy = function(pPlayer, baselineContext)
        return not isPolicyAdoptionApplied(pPlayer, baselineContext)
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local adopted = isPolicyAdoptionApplied(pPlayer, baselineContext)
        local cultureBefore = (type(baselineContext.cultureBefore) == "number")
            and baselineContext.cultureBefore or 0
        local cultureAfter = (pPlayer ~= nil and pPlayer.GetJONSCulture ~= nil and pPlayer:GetJONSCulture())
            or cultureBefore
        local freeBefore = (type(baselineContext.freePoliciesBefore) == "number")
            and baselineContext.freePoliciesBefore or 0
        local freeAfter = (pPlayer ~= nil and pPlayer.GetNumFreePolicies ~= nil and pPlayer:GetNumFreePolicies())
            or freeBefore
        local nextCostAfter = (pPlayer ~= nil and pPlayer.GetNextPolicyCost ~= nil and pPlayer:GetNextPolicyCost()) or 0

        local errorReason = nil
        if not adopted then
            if timedOut then
                errorReason = "Policy adoption did not apply before settlement timeout"
            else
                errorReason = "Policy adoption did not apply"
            end
        end

        return {
            __is_object = true,
            adopted = adopted,
            error_reason = errorReason,
            target_category = baselineContext.targetCategory,
            target_id = baselineContext.targetId,
            target_type = baselineContext.targetType,
            culture_before = cultureBefore,
            culture_after = cultureAfter,
            free_policies_before = freeBefore,
            free_policies_after = freeAfter,
            next_policy_cost_after = nextCostAfter,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

-- -----------------------------------------------------------------------------
-- 第 2 节：WP-C 宗教全系统、意识形态、伟人与考古写执行及异步结算注册
-- -----------------------------------------------------------------------------

-- 信仰购买伟人对应政策分支完成度要求（严格对齐 ChooseFaithGreatPerson.lua:40-66）
local FAITH_GP_POLICY_REQUIREMENTS = {
    UNIT_MERCHANT = "POLICY_BRANCH_COMMERCE",
    UNIT_SCIENTIST = "POLICY_BRANCH_RATIONALISM",
    UNIT_WRITER = "POLICY_BRANCH_AESTHETICS",
    UNIT_ARTIST = "POLICY_BRANCH_AESTHETICS",
    UNIT_MUSICIAN = "POLICY_BRANCH_AESTHETICS",
    UNIT_GREAT_GENERAL = "POLICY_BRANCH_HONOR",
    UNIT_GREAT_ADMIRAL = "POLICY_BRANCH_EXPLORATION",
    UNIT_ENGINEER = "POLICY_BRANCH_TRADITION",
}

-- 考古抉择语义名到原生 choiceID 的双向映射（严格对齐 ChooseArchaeologyPopup.lua）
local ARCHAEOLOGY_CHOICE_BY_NAME = {
    LANDMARK = 1,
    ARTIFACT_PLAYER1 = 2,
    ARTIFACT_PLAYER2 = 3,
    CULTURAL_RENAISSANCE = 4,
    WRITTEN_ARTIFACT = 5,
}

local ARCHAEOLOGY_NAME_BY_ID = {
    [1] = "LANDMARK",
    [2] = "ARTIFACT_PLAYER1",
    [3] = "ARTIFACT_PLAYER2",
    [4] = "CULTURAL_RENAISSANCE",
    [5] = "WRITTEN_ARTIFACT",
}

-- -----------------------------------------------------------------------------
-- 函数：tryCloseNativePopup(controlPath)
-- 做什么：若指定路径的原生弹窗处于打开可见态，则经 UIManager:DequeuePopup 安全关窗。
-- 为什么：原生弹窗 ShowHideHandler 在隐藏时自动释放 TurnTimerSemaphore 与发送
--         SerialEventGameMessagePopupProcessed，避免模态残留阻塞 end_turn。
-- 输入：controlPath（如 "/InGame/ChooseArchaeologyPopup"）。
-- 输出：boolean（是否执行了关窗）。
-- -----------------------------------------------------------------------------
local function tryCloseNativePopup(controlPath)
    if type(controlPath) ~= "string" or controlPath == "" then
        return false
    end
    if ContextPtr == nil or ContextPtr.LookUpControl == nil then
        return false
    end
    local okLook, ctrl = pcall(ContextPtr.LookUpControl, ContextPtr, controlPath)
    if not okLook or ctrl == nil then
        return false
    end
    local isHidden = false
    if ctrl.IsHidden ~= nil then
        local okH, hVal = pcall(ctrl.IsHidden, ctrl)
        if okH and hVal == true then
            isHidden = true
        end
    end
    if isHidden then
        return false
    end
    if UIManager ~= nil and UIManager.DequeuePopup ~= nil then
        local okD = pcall(UIManager.DequeuePopup, UIManager, ctrl)
        if okD then
            debugLog("Auto-closed native popup: " .. controlPath)
            return true
        end
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：readBlockingTypeName(activePlayerID)
-- 做什么：通过 CAB_Collector.GetEndTurnStatus 读取当前最新回合阻塞枚举名。
-- 为什么：在跨帧结算 finalize 中附带 blocking_after 便于外部确认硬阻塞已解除。
-- 输入：activePlayerID（玩家整数 ID）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function readBlockingTypeName(activePlayerID)
    if type(CAB_Collector) == "table" and type(CAB_Collector.GetEndTurnStatus) == "function" then
        local status = CAB_Collector.GetEndTurnStatus(activePlayerID)
        if type(status) == "table" and type(status.blocking_type_name) == "string" then
            return status.blocking_type_name
        end
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：isIdInGamePool(poolMethodName, targetId) / resolveBeliefInPool(keyOrId, poolMethodName)
-- 做什么：解析 GameInfo.Beliefs 条目并校验其存在于指定 Game.GetAvailable*Beliefs() 池中。
-- 为什么：严格落实 E-02 前置校验，杜绝将已被他国抢占或类别不匹配的信条发给引擎。
-- 输入：keyOrId（string | int）、poolMethodName（string）。
-- 输出：(beliefId, beliefType, errMsg)。
-- -----------------------------------------------------------------------------
local function isIdInGamePool(poolMethodName, targetId)
    if Game == nil or type(Game[poolMethodName]) ~= "function" then
        return false, "Game." .. tostring(poolMethodName) .. " is unavailable"
    end
    local ok, list = pcall(Game[poolMethodName])
    if not ok or type(list) ~= "table" then
        return false, "Failed to query " .. tostring(poolMethodName)
    end
    for _, id in ipairs(list) do
        if id == targetId then
            return true, nil
        end
    end
    return false, nil
end

local function resolveBeliefInPool(keyOrId, poolMethodName)
    local beliefId, beliefType = resolveGameInfoEntry(GameInfo and GameInfo.Beliefs, keyOrId)
    if beliefId == nil or beliefType == nil then
        return nil, nil, "Unknown belief identifier: " .. tostring(keyOrId)
    end
    local inPool, poolErr = isIdInGamePool(poolMethodName, beliefId)
    if poolErr ~= nil then
        return nil, nil, poolErr
    end
    if not inPool then
        return nil, nil, "Belief is not available in " .. tostring(poolMethodName) .. ": " .. beliefType
    end
    return beliefId, beliefType, nil
end

-- -----------------------------------------------------------------------------
-- 函数：countReligionBeliefs(religionId)
-- 做什么：统计指定宗教当前已绑定的信条数量。
-- 为什么：用于强化宗教与添加改革信条的跨帧落地校验。
-- 输入：religionId（整数 ID）。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function countReligionBeliefs(religionId)
    if not isInteger(religionId) or religionId < 0 then
        return 0
    end
    if Game == nil or type(Game.GetBeliefsInReligion) ~= "function" then
        return 0
    end
    local ok, list = pcall(Game.GetBeliefsInReligion, religionId)
    if ok and type(list) == "table" then
        return #list
    end
    return 0
end

-- -----------------------------------------------------------------------------
-- 函数：resolveReligionCityCoords(pPlayer, params, popupMeta)
-- 做什么：按优先级解析创教/强教坐标（入参 → 弹窗捕获 → 己方大预言家 → 圣城/首都）。
-- 为什么：Network.SendFoundReligion / SendEnhanceReligion 需传入合法城市坐标。
-- 输入：pPlayer、params（表）、popupMeta（可选表）。
-- 输出：(cityX, cityY)。
-- -----------------------------------------------------------------------------
local function resolveReligionCityCoords(activePlayerID, pPlayer, params, popupMeta)
    if type(params) == "table" and isInteger(params.city_x) and isInteger(params.city_y) then
        return params.city_x, params.city_y
    end
    if type(popupMeta) == "table" and isInteger(popupMeta.religion_city_x) and isInteger(popupMeta.religion_city_y) then
        return popupMeta.religion_city_x, popupMeta.religion_city_y
    end
    if pPlayer.Units ~= nil and GameInfo ~= nil and GameInfo.Units ~= nil then
        for pUnit in pPlayer:Units() do
            if isUnitAlive(pUnit) then
                local row = GameInfo.Units[pUnit:GetUnitType()]
                if row ~= nil and row.Type == "UNIT_PROPHET" then
                    return pUnit:GetX(), pUnit:GetY()
                end
            end
        end
    end
    local relId = (pPlayer.GetReligionCreatedByPlayer ~= nil and pPlayer:GetReligionCreatedByPlayer()) or -1
    if isInteger(relId) and relId >= 0 and Game ~= nil and type(Game.GetHolyCityForReligion) == "function" then
        local okH, pHoly = pcall(Game.GetHolyCityForReligion, relId, activePlayerID)
        if okH and pHoly ~= nil then
            return pHoly:GetX(), pHoly:GetY()
        end
    end
    if pPlayer.GetCapitalCity ~= nil then
        local okC, pCap = pcall(pPlayer.GetCapitalCity, pPlayer)
        if okC and pCap ~= nil then
            return pCap:GetX(), pCap:GetY()
        end
    end
    return -1, -1
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.FoundPantheon(activePlayerID, beliefKeyOrId)  [WP-C]
-- 做什么：校验并创立万神殿，下发 Network.SendFoundPantheon 并返回 FOUND_PANTHEON
--         短延迟异步结算基线，解除 ENDTURN_BLOCKING_FOUND_PANTHEON。
-- 为什么：严格落实 E-01/E-02 与 WP-0 实机定论，发包后自动清理可能开启的原生弹窗。
-- 输入：activePlayerID (int)、beliefKeyOrId (string | int)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.FoundPantheon(activePlayerID, beliefKeyOrId)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if isGameOptionEnabled("GAMEOPTION_NO_RELIGION") then
        return false, "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)", nil
    end
    if safeCallBool(pPlayer, "HasCreatedPantheon") then
        return false, "Player has already founded a pantheon", nil
    end
    if not safeCallBool(pPlayer, "CanCreatePantheon", true) then
        return false, "Player cannot create a pantheon right now (insufficient faith or too late)", nil
    end

    local beliefId, beliefType, bErr = resolveBeliefInPool(beliefKeyOrId, "GetAvailablePantheonBeliefs")
    if beliefId == nil then
        return false, bErr, nil
    end
    if Network == nil or Network.SendFoundPantheon == nil then
        return false, "Network.SendFoundPantheon is unavailable", nil
    end

    local faithBefore = (pPlayer.GetFaith ~= nil and pPlayer:GetFaith()) or 0
    Network.SendFoundPantheon(activePlayerID, beliefId)
    tryCloseNativePopup("/InGame/ChoosePantheonPopup")

    debugLog("FoundPantheon dispatched belief=" .. beliefType .. " id=" .. tostring(beliefId))

    return true, nil, {
        settlementKind = "FOUND_PANTHEON",
        activePlayerID = activePlayerID,
        actionType = "FOUND_PANTHEON",
        beliefId = beliefId,
        beliefType = beliefType,
        faithBefore = faithBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.FoundOrEnhanceReligion(activePlayerID, mode, params, popupMeta)  [WP-C]
-- 做什么：统一处理创立宗教（FOUND）、强化宗教（ENHANCE）与添加宗教改革信条（REFORMATION），
--         下发对应原生 NetMessage 并返回 RELIGION_ACTION 短延迟异步结算基线。
-- 为什么：
--   1. 严格对齐 ChooseReligionPopup.lua:599-622（含未创万神殿与拜占庭 UA 4 信条槽装配）；
--   2. 严格对齐 ChoosePantheonPopup.lua:163（改革信条复用 Network.SendFoundPantheon）；
--   3. 严格落实 WP-0 实机定论，不依赖不存在的 Game.GetAvailableReligions。
-- 输入：activePlayerID (int)、mode ("FOUND"|"ENHANCE"|"REFORMATION")、params (table)、popupMeta (table|nil)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.FoundOrEnhanceReligion(activePlayerID, mode, params, popupMeta)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if isGameOptionEnabled("GAMEOPTION_NO_RELIGION") then
        return false, "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)", nil
    end
    if type(mode) ~= "string" or mode == "" then
        return false, "Missing or invalid religion mode (expected FOUND, ENHANCE, or REFORMATION)", nil
    end
    local normMode = string.upper(mode)
    local p = (type(params) == "table") and params or {}
    local noBeliefId = (BeliefTypes and BeliefTypes.NO_BELIEF) or -1
    local customName = (type(p.custom_name) == "string") and p.custom_name or ""

    if normMode == "FOUND" then
        if safeCallBool(pPlayer, "HasCreatedReligion") then
            return false, "Player has already founded a religion", nil
        end
        local relKey = p.religion or p.religion_id or p.religion_type
        local relId, relType = resolveGameInfoEntry(GameInfo and GameInfo.Religions, relKey)
        if relId == nil or relType == nil then
            return false, "Unknown religion identifier: " .. tostring(relKey), nil
        end
        if relType == "RELIGION_PANTHEON" then
            return false, "RELIGION_PANTHEON cannot be selected as a founded religion", nil
        end
        if Game ~= nil and type(Game.HasBeenFounded) == "function" then
            local okF, founded = pcall(Game.HasBeenFounded, relId)
            if okF and founded == true then
                return false, "Religion has already been founded: " .. relType, nil
            end
        end

        local founderKey = p.founder_belief or p.founder_belief_id
        local followerKey = p.follower_belief or p.follower_belief_id
        local founderId, _, fErr = resolveBeliefInPool(founderKey, "GetAvailableFounderBeliefs")
        if founderId == nil then
            return false, fErr, nil
        end
        local followerId, _, flErr = resolveBeliefInPool(followerKey, "GetAvailableFollowerBeliefs")
        if followerId == nil then
            return false, flErr, nil
        end

        local beliefsToSend = { noBeliefId, noBeliefId, noBeliefId, noBeliefId }
        local slotIdx = 1
        local usedBeliefs = {}

        if not safeCallBool(pPlayer, "HasCreatedPantheon") then
            local panKey = p.pantheon_belief or p.pantheon_belief_id
            local panId, _, pErr = resolveBeliefInPool(panKey, "GetAvailablePantheonBeliefs")
            if panId == nil then
                return false, "Player has no pantheon yet; valid pantheon_belief is required (" .. tostring(pErr) .. ")", nil
            end
            beliefsToSend[slotIdx] = panId
            usedBeliefs[panId] = true
            slotIdx = slotIdx + 1
        end

        beliefsToSend[slotIdx] = founderId
        usedBeliefs[founderId] = true
        slotIdx = slotIdx + 1

        beliefsToSend[slotIdx] = followerId
        usedBeliefs[followerId] = true
        slotIdx = slotIdx + 1

        if safeCallBool(pPlayer, "IsTraitBonusReligiousBelief") then
            local bonusKey = p.bonus_belief or p.bonus_belief_id
            local bonusId, bonusType = resolveGameInfoEntry(GameInfo and GameInfo.Beliefs, bonusKey)
            if bonusId == nil or bonusType == nil then
                return false, "Byzantine UA requires a valid bonus_belief: " .. tostring(bonusKey), nil
            end
            if usedBeliefs[bonusId] then
                return false, "bonus_belief duplicates another selected belief: " .. bonusType, nil
            end
            local inAnyPool = isIdInGamePool("GetAvailablePantheonBeliefs", bonusId)
                or isIdInGamePool("GetAvailableFounderBeliefs", bonusId)
                or isIdInGamePool("GetAvailableFollowerBeliefs", bonusId)
                or isIdInGamePool("GetAvailableEnhancerBeliefs", bonusId)
            if not inAnyPool then
                return false, "bonus_belief is not currently available: " .. bonusType, nil
            end
            beliefsToSend[slotIdx] = bonusId
        end

        if Network == nil or Network.SendFoundReligion == nil then
            return false, "Network.SendFoundReligion is unavailable", nil
        end
        local cityX, cityY = resolveReligionCityCoords(activePlayerID, pPlayer, p, popupMeta)
        Network.SendFoundReligion(
            activePlayerID, relId, customName,
            beliefsToSend[1], beliefsToSend[2], beliefsToSend[3], beliefsToSend[4],
            cityX, cityY
        )
        tryCloseNativePopup("/InGame/ChooseReligionPopup")

        debugLog("FoundReligion dispatched rel=" .. relType .. " coords=(" .. tostring(cityX) .. "," .. tostring(cityY) .. ")")
        return true, nil, {
            settlementKind = "RELIGION_ACTION",
            activePlayerID = activePlayerID,
            actionType = "FOUND_RELIGION",
            mode = "FOUND",
            religionId = relId,
            religionType = relType,
            beliefCountBefore = 0,
            minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
            maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
        }
    elseif normMode == "ENHANCE" then
        if not safeCallBool(pPlayer, "HasCreatedReligion") then
            return false, "Player must found a religion before enhancing it", nil
        end
        local relId = (pPlayer.GetReligionCreatedByPlayer ~= nil and pPlayer:GetReligionCreatedByPlayer()) or -1
        if not isInteger(relId) or relId < 0 then
            return false, "Player religion ID is invalid", nil
        end

        local followerKey = p.follower_belief or p.follower_belief_id
        local enhancerKey = p.enhancer_belief or p.enhancer_belief_id
        local followerId, _, flErr = resolveBeliefInPool(followerKey, "GetAvailableFollowerBeliefs")
        if followerId == nil then
            return false, flErr, nil
        end
        local enhancerId, _, enErr = resolveBeliefInPool(enhancerKey, "GetAvailableEnhancerBeliefs")
        if enhancerId == nil then
            return false, enErr, nil
        end

        if Network == nil or Network.SendEnhanceReligion == nil then
            return false, "Network.SendEnhanceReligion is unavailable", nil
        end
        local beliefCountBefore = countReligionBeliefs(relId)
        local cityX, cityY = resolveReligionCityCoords(activePlayerID, pPlayer, p, popupMeta)
        Network.SendEnhanceReligion(activePlayerID, relId, customName, followerId, enhancerId, cityX, cityY)
        tryCloseNativePopup("/InGame/ChooseReligionPopup")

        debugLog("EnhanceReligion dispatched relId=" .. tostring(relId))
        return true, nil, {
            settlementKind = "RELIGION_ACTION",
            activePlayerID = activePlayerID,
            actionType = "ENHANCE_RELIGION",
            mode = "ENHANCE",
            religionId = relId,
            beliefCountBefore = beliefCountBefore,
            minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
            maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
        }
    elseif normMode == "REFORMATION" then
        if not safeCallBool(pPlayer, "HasCreatedReligion") then
            return false, "Player must found a religion to add a reformation belief", nil
        end
        local relId = (pPlayer.GetReligionCreatedByPlayer ~= nil and pPlayer:GetReligionCreatedByPlayer()) or -1
        local refKey = p.reformation_belief or p.belief or p.belief_id or p.belief_type
        local refId, refType, rErr = resolveBeliefInPool(refKey, "GetAvailableReformationBeliefs")
        if refId == nil then
            return false, rErr, nil
        end
        if Network == nil or Network.SendFoundPantheon == nil then
            return false, "Network.SendFoundPantheon is unavailable", nil
        end

        local beliefCountBefore = countReligionBeliefs(relId)
        Network.SendFoundPantheon(activePlayerID, refId)
        tryCloseNativePopup("/InGame/ChoosePantheonPopup")

        debugLog("AddReformationBelief dispatched belief=" .. refType .. " id=" .. tostring(refId))
        return true, nil, {
            settlementKind = "RELIGION_ACTION",
            activePlayerID = activePlayerID,
            actionType = "ADD_REFORMATION_BELIEF",
            mode = "REFORMATION",
            religionId = relId,
            beliefId = refId,
            beliefType = refType,
            beliefCountBefore = beliefCountBefore,
            minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
            maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
        }
    end

    return false, "Unsupported religion mode: " .. tostring(mode), nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.SetFaithPurchasePreference(activePlayerID, purchaseType, itemKeyOrId)  [WP-C]
-- 做什么：设置自动信仰购买偏好（停用/自动存先知/自动购指定单位/自动购指定建筑），
--         下发 Network.SendFaithPurchase 并返回 FAITH_PURCHASE_PREF 结算基线。
-- 为什么：严格对齐 ReligionOverview.lua:389-426，前置校验可购性避免无效配置。
-- 输入：activePlayerID (int)、purchaseType (string)、itemKeyOrId (string | int | nil)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.SetFaithPurchasePreference(activePlayerID, purchaseType, itemKeyOrId)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if isGameOptionEnabled("GAMEOPTION_NO_RELIGION") then
        return false, "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)", nil
    end
    if type(purchaseType) ~= "string" or purchaseType == "" then
        return false, "Missing or invalid purchase_type", nil
    end

    local normType = string.upper(purchaseType)
    local noAutoId = (FaithPurchaseTypes and FaithPurchaseTypes.NO_AUTOMATIC_FAITH_PURCHASE) or 0
    local saveProphetId = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_SAVE_PROPHET) or 1
    local unitTypeEnum = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_UNIT) or 2
    local bldTypeEnum = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_BUILDING) or 3
    local faithYieldId = (YieldTypes and YieldTypes.YIELD_FAITH) or 5

    local targetTypeEnum = nil
    local targetItemId = 0
    local targetItemType = nil

    if normType == "NONE" or normType == "PROMPT" or normType == "NO_AUTOMATIC_FAITH_PURCHASE" then
        targetTypeEnum = noAutoId
        targetItemId = 0
    elseif normType == "SAVE_PROPHET" or normType == "FAITH_PURCHASE_SAVE_PROPHET" then
        local pantheonId = (ReligionTypes and ReligionTypes.RELIGION_PANTHEON) or 0
        local playerRelId = (pPlayer.GetReligionCreatedByPlayer ~= nil and pPlayer:GetReligionCreatedByPlayer()) or -1
        local stillToFound = (Game ~= nil and type(Game.GetNumReligionsStillToFound) == "function")
            and (select(2, pcall(Game.GetNumReligionsStillToFound)) or 0) or 0
        local industrialEraId = (GameInfo ~= nil and GameInfo.Eras ~= nil and GameInfo.Eras["ERA_INDUSTRIAL"] ~= nil)
            and GameInfo.Eras["ERA_INDUSTRIAL"].ID or nil
        local playerEra = (pPlayer.GetCurrentEra ~= nil and pPlayer:GetCurrentEra()) or 0
        if (playerRelId <= pantheonId and stillToFound <= 0)
            or (industrialEraId ~= nil and playerEra >= industrialEraId)
        then
            return false, "Cannot save for Great Prophet in current era or religion state", nil
        end
        targetTypeEnum = saveProphetId
        targetItemId = 0
    elseif normType == "UNIT" or normType == "FAITH_PURCHASE_UNIT" then
        local uId, uType = resolveGameInfoEntry(GameInfo and GameInfo.Units, itemKeyOrId)
        if uId == nil or uType == nil then
            return false, "Unknown unit identifier for faith purchase: " .. tostring(itemKeyOrId), nil
        end
        if not safeCallBool(pPlayer, "IsCanPurchaseAnyCity", false, true, uId, -1, faithYieldId) then
            return false, "Unit is not available for faith purchase in any city: " .. uType, nil
        end
        if pPlayer.DoesUnitPassFaithPurchaseCheck ~= nil and not safeCallBool(pPlayer, "DoesUnitPassFaithPurchaseCheck", uId) then
            return false, "Unit does not pass faith purchase check: " .. uType, nil
        end
        targetTypeEnum = unitTypeEnum
        targetItemId = uId
        targetItemType = uType
    elseif normType == "BUILDING" or normType == "FAITH_PURCHASE_BUILDING" then
        local bId, bType = resolveGameInfoEntry(GameInfo and GameInfo.Buildings, itemKeyOrId)
        if bId == nil or bType == nil then
            return false, "Unknown building identifier for faith purchase: " .. tostring(itemKeyOrId), nil
        end
        if not safeCallBool(pPlayer, "IsCanPurchaseAnyCity", false, true, -1, bId, faithYieldId) then
            return false, "Building is not available for faith purchase in any city: " .. bType, nil
        end
        targetTypeEnum = bldTypeEnum
        targetItemId = bId
        targetItemType = bType
    else
        return false, "Unsupported purchase_type: " .. tostring(purchaseType), nil
    end

    if Network == nil or Network.SendFaithPurchase == nil then
        return false, "Network.SendFaithPurchase is unavailable", nil
    end

    Network.SendFaithPurchase(activePlayerID, targetTypeEnum, targetItemId)
    debugLog("SetFaithPurchasePreference dispatched type=" .. tostring(targetTypeEnum) .. " item=" .. tostring(targetItemId))

    return true, nil, {
        settlementKind = "FAITH_PURCHASE_PREF",
        activePlayerID = activePlayerID,
        actionType = "SET_FAITH_PURCHASE_PREFERENCE",
        purchaseType = normType,
        targetTypeEnum = targetTypeEnum,
        targetItemId = targetItemId,
        targetItemType = targetItemType,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ChooseIdeology(activePlayerID, ideologyBranchKeyOrId, isRevolution)  [WP-C]
-- 做什么：首次选择意识形态（Network.SendIdeologyChoice）或高不满度下革命切换意识形态
--         （Network.SendChangeIdeology），并返回 CHOOSE_IDEOLOGY 短延迟异步结算基线。
-- 为什么：严格对齐 ChooseIdeologyPopup.lua:263 与 SocialPolicyPopup.lua:729-737, 1264。
-- 输入：activePlayerID (int)、ideologyBranchKeyOrId (string | int | nil)、isRevolution (boolean | nil)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ChooseIdeology(activePlayerID, ideologyBranchKeyOrId, isRevolution)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if isGameOptionEnabled("GAMEOPTION_NO_POLICIES") then
        return false, "Policies/Ideologies are disabled by game options (GAMEOPTION_NO_POLICIES)", nil
    end

    local currentIdeologyId = (pPlayer.GetLateGamePolicyTree ~= nil and pPlayer:GetLateGamePolicyTree()) or -1

    if isRevolution == true then
        if currentIdeologyId < 0 then
            return false, "Player has not adopted an ideology yet; cannot trigger revolution", nil
        end
        local unhappiness = (pPlayer.GetPublicOpinionUnhappiness ~= nil and pPlayer:GetPublicOpinionUnhappiness()) or 0
        if unhappiness <= 0 then
            return false, "Public opinion unhappiness is 0; ideology revolution is not allowed", nil
        end
        local preferredId = (pPlayer.GetPublicOpinionPreferredIdeology ~= nil and pPlayer:GetPublicOpinionPreferredIdeology()) or -1
        if not isInteger(preferredId) or preferredId < 0 or preferredId == currentIdeologyId then
            return false, "No valid preferred ideology available for revolution", nil
        end
        local prefRow = (GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil)
            and GameInfo.PolicyBranchTypes[preferredId] or nil
        local prefType = (prefRow ~= nil and prefRow.Type) or tostring(preferredId)

        if ideologyBranchKeyOrId ~= nil then
            local reqId, reqType = resolveGameInfoEntry(GameInfo and GameInfo.PolicyBranchTypes, ideologyBranchKeyOrId)
            if reqId == nil or reqId ~= preferredId then
                return false, "Requested ideology (" .. tostring(reqType or ideologyBranchKeyOrId)
                    .. ") does not match public opinion preferred ideology (" .. prefType .. ")", nil
            end
        end

        if Network == nil or Network.SendChangeIdeology == nil then
            return false, "Network.SendChangeIdeology is unavailable", nil
        end
        Network.SendChangeIdeology()
        debugLog("ChooseIdeology(REVOLUTION) dispatched target=" .. prefType)

        return true, nil, {
            settlementKind = "CHOOSE_IDEOLOGY",
            activePlayerID = activePlayerID,
            actionType = "CHOOSE_IDEOLOGY",
            isRevolution = true,
            expectedBranchId = preferredId,
            expectedBranchType = prefType,
            minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
            maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
        }
    end

    if currentIdeologyId >= 0 then
        return false, "Player has already adopted an ideology; set is_revolution=true to switch", nil
    end

    local branchId, branchType = resolveGameInfoEntry(GameInfo and GameInfo.PolicyBranchTypes, ideologyBranchKeyOrId)
    if branchId == nil or branchType == nil then
        return false, "Unknown ideology branch identifier: " .. tostring(ideologyBranchKeyOrId), nil
    end
    local branchRow = GameInfo.PolicyBranchTypes[branchId]
    if branchRow == nil or branchRow.PurchaseByLevel ~= true then
        return false, "Policy branch is not an ideology (PurchaseByLevel ~= true): " .. branchType, nil
    end
    if Network == nil or Network.SendIdeologyChoice == nil then
        return false, "Network.SendIdeologyChoice is unavailable", nil
    end

    Network.SendIdeologyChoice(activePlayerID, branchId)
    tryCloseNativePopup("/InGame/ChooseIdeologyPopup")
    debugLog("ChooseIdeology(FIRST) dispatched branch=" .. branchType .. " id=" .. tostring(branchId))

    return true, nil, {
        settlementKind = "CHOOSE_IDEOLOGY",
        activePlayerID = activePlayerID,
        actionType = "CHOOSE_IDEOLOGY",
        isRevolution = false,
        expectedBranchId = branchId,
        expectedBranchType = branchType,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ChooseFreeGreatPerson(activePlayerID, unitTypeKeyOrId, sourceKind)  [WP-C]
-- 做什么：统一处理自由伟人（FREE）、信仰伟人（FAITH）与玛雅长计历（MAYA）三类伟人阻塞，
--         下发对应原生 NetMessage 并返回 CHOOSE_GREAT_PERSON 异步结算基线。
-- 为什么：严格复刻 ChooseFreeItem.lua / ChooseFaithGreatPerson.lua / ChooseMayaBonus.lua
--         资格守卫，避免发送不满足政策/巴克图前置的非法伟人选择。
-- 输入：activePlayerID (int)、unitTypeKeyOrId (string | int)、sourceKind ("FREE"|"FAITH"|"MAYA"|nil)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ChooseFreeGreatPerson(activePlayerID, unitTypeKeyOrId, sourceKind)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    local unitId, unitType = resolveGameInfoEntry(GameInfo and GameInfo.Units, unitTypeKeyOrId)
    if unitId == nil or unitType == nil then
        return false, "Unknown great person unit identifier: " .. tostring(unitTypeKeyOrId), nil
    end
    local unitRow = GameInfo.Units[unitId]
    if unitRow == nil or unitRow.Special ~= "SPECIALUNIT_PEOPLE" then
        return false, "Unit is not a Great Person (SPECIALUNIT_PEOPLE): " .. unitType, nil
    end

    local freeCnt = (pPlayer.GetNumFreeGreatPeople ~= nil and pPlayer:GetNumFreeGreatPeople()) or 0
    local faithCnt = (pPlayer.GetNumFaithGreatPeople ~= nil and pPlayer:GetNumFaithGreatPeople()) or 0
    local mayaCnt = (pPlayer.GetNumMayaBoosts ~= nil and pPlayer:GetNumMayaBoosts()) or 0

    local kind = nil
    if type(sourceKind) == "string" and sourceKind ~= "" then
        kind = string.upper(sourceKind)
    else
        local blockingName = readBlockingTypeName(activePlayerID)
        if blockingName == "ENDTURN_BLOCKING_FREE_ITEMS" and freeCnt > 0 then
            kind = "FREE"
        elseif blockingName == "ENDTURN_BLOCKING_FAITH_GREAT_PERSON" and faithCnt > 0 then
            kind = "FAITH"
        elseif blockingName == "ENDTURN_BLOCKING_MAYA_LONG_COUNT" and mayaCnt > 0 then
            kind = "MAYA"
        elseif freeCnt > 0 then
            kind = "FREE"
        elseif faithCnt > 0 then
            kind = "FAITH"
        elseif mayaCnt > 0 then
            kind = "MAYA"
        else
            return false, "No pending free/faith/maya great person choice available", nil
        end
    end

    if kind ~= "FREE" and kind ~= "FAITH" and kind ~= "MAYA" then
        return false, "Unsupported source_kind (expected FREE, FAITH, or MAYA): " .. tostring(sourceKind), nil
    end

    if not safeCallBool(pPlayer, "CanTrain", unitId, true, true, true, false) then
        return false, "Player cannot select this Great Person unit: " .. unitType, nil
    end

    local countBefore = 0
    if kind == "FREE" then
        if freeCnt <= 0 then
            return false, "No pending free Great Person choice (GetNumFreeGreatPeople == 0)", nil
        end
        if unitRow.FoundReligion == true and not safeCallBool(pPlayer, "HasCreatedPantheon") then
            return false, "Great Prophet requires pantheon for free Great Person choice", nil
        end
        if Network == nil or Network.SendGreatPersonChoice == nil then
            return false, "Network.SendGreatPersonChoice is unavailable", nil
        end
        countBefore = freeCnt
        Network.SendGreatPersonChoice(activePlayerID, unitId)
        tryCloseNativePopup("/InGame/ChooseFreeItem")
    elseif kind == "FAITH" then
        if faithCnt <= 0 then
            return false, "No pending faith Great Person choice (GetNumFaithGreatPeople == 0)", nil
        end
        if unitType == "UNIT_PROPHET" then
            local stillToFound = (Game ~= nil and type(Game.GetNumReligionsStillToFound) == "function")
                and (select(2, pcall(Game.GetNumReligionsStillToFound)) or 0) or 0
            if (not safeCallBool(pPlayer, "HasCreatedPantheon"))
                or ((not safeCallBool(pPlayer, "HasCreatedReligion")) and stillToFound <= 0)
            then
                return false, "Great Prophet is unavailable from faith Great Person choice", nil
            end
        else
            local reqBranchType = FAITH_GP_POLICY_REQUIREMENTS[unitType]
            if reqBranchType ~= nil and GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil then
                local bRow = GameInfo.PolicyBranchTypes[reqBranchType]
                if bRow ~= nil and isInteger(bRow.ID) and not safeCallBool(pPlayer, "IsPolicyBranchFinished", bRow.ID) then
                    return false, "Faith Great Person " .. unitType .. " requires finished branch " .. reqBranchType, nil
                end
            end
        end
        if Network == nil or Network.SendFaithGreatPersonChoice == nil then
            return false, "Network.SendFaithGreatPersonChoice is unavailable", nil
        end
        countBefore = faithCnt
        Network.SendFaithGreatPersonChoice(activePlayerID, unitId)
        tryCloseNativePopup("/InGame/ChooseFaithGreatPerson")
    else
        if mayaCnt <= 0 then
            return false, "No pending Maya Long Count choice (GetNumMayaBoosts == 0)", nil
        end
        local earlierBaktun = (pPlayer.GetUnitBaktun ~= nil and pPlayer:GetUnitBaktun(unitId)) or 0
        if earlierBaktun > 0 and not safeCallBool(pPlayer, "IsFreeMayaGreatPersonChoice") then
            return false, "Great Person already chosen in earlier Maya Baktun " .. tostring(earlierBaktun) .. ": " .. unitType, nil
        end
        if Network == nil or Network.SendMayaBonusChoice == nil then
            return false, "Network.SendMayaBonusChoice is unavailable", nil
        end
        countBefore = mayaCnt
        Network.SendMayaBonusChoice(activePlayerID, unitId)
        tryCloseNativePopup("/InGame/ChooseMayaBonus")
    end

    debugLog("ChooseFreeGreatPerson dispatched kind=" .. kind .. " unit=" .. unitType)

    return true, nil, {
        settlementKind = "CHOOSE_GREAT_PERSON",
        activePlayerID = activePlayerID,
        actionType = "CHOOSE_GREAT_PERSON",
        sourceKind = kind,
        unitId = unitId,
        unitType = unitType,
        countBefore = countBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ChooseArchaeologyAction(activePlayerID, plotX, plotY, choice, unitID, popupMeta)  [WP-C]
-- 做什么：校验并提交考古挖掘抉择（1=地标/2=玩家1文物/3=玩家2文物/4=文化复兴/5=书面文物），
--         下发 Network.SendArchaeologyChoice 并返回 CHOOSE_ARCHAEOLOGY 短延迟异步结算基线。
-- 为什么：严格对齐 ChooseArchaeologyPopup.lua:96-360，校验书面/普通文物与槽位合法性，
--         发包后自动关闭可能开启的原生 ChooseArchaeologyPopup。
-- 输入：activePlayerID (int)、plotX/plotY (int|nil)、choice (int 1..5 | string)、
--       unitID (int|nil)、popupMeta (table|nil)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ChooseArchaeologyAction(activePlayerID, plotX, plotY, choice, unitID, popupMeta)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    if pPlayer.GetNextDigCompletePlot == nil then
        return false, "Player:GetNextDigCompletePlot is unavailable", nil
    end
    local okDig, pDigPlot = pcall(pPlayer.GetNextDigCompletePlot, pPlayer)
    if not okDig or pDigPlot == nil then
        return false, "No pending archaeology dig complete plot", nil
    end

    local digX, digY = pDigPlot:GetX(), pDigPlot:GetY()
    if plotX ~= nil or plotY ~= nil then
        if (not isInteger(plotX)) or (not isInteger(plotY)) then
            return false, "Invalid plot_x/plot_y: expected finite integers", nil
        end
        if plotX ~= digX or plotY ~= digY then
            return false, string.format(
                "Plot (%d,%d) does not match pending dig plot (%d,%d)",
                plotX, plotY, digX, digY
            ), nil
        end
    end

    local choiceId = nil
    if isInteger(choice) then
        choiceId = choice
    elseif type(choice) == "string" and choice ~= "" then
        choiceId = ARCHAEOLOGY_CHOICE_BY_NAME[string.upper(choice)]
    end
    if choiceId == nil or ARCHAEOLOGY_NAME_BY_ID[choiceId] == nil then
        return false, "Invalid archaeology choice (expected 1..5 or LANDMARK/ARTIFACT_PLAYER1/ARTIFACT_PLAYER2/CULTURAL_RENAISSANCE/WRITTEN_ARTIFACT): " .. tostring(choice), nil
    end

    local isWritten = safeCallBool(pDigPlot, "HasWrittenArtifact")
    local artSlotId = (GameInfo ~= nil and GameInfo.GreatWorkSlots ~= nil
        and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_ART_ARTIFACT"] ~= nil)
        and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_ART_ARTIFACT"].ID or nil
    local writingSlotId = (GameInfo ~= nil and GameInfo.GreatWorkSlots ~= nil
        and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_LITERATURE"] ~= nil)
        and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_LITERATURE"].ID or nil

    if isWritten then
        if choiceId ~= 4 and choiceId ~= 5 then
            return false, "Written artifact site only supports choices 4 (CULTURAL_RENAISSANCE) or 5 (WRITTEN_ARTIFACT)", nil
        end
        if choiceId == 5 and (writingSlotId == nil or not safeCallBool(pPlayer, "HasAvailableGreatWorkSlot", writingSlotId)) then
            return false, "No available Great Work of Writing slot for WRITTEN_ARTIFACT", nil
        end
    else
        if choiceId ~= 1 and choiceId ~= 2 and choiceId ~= 3 then
            return false, "Standard artifact site only supports choices 1 (LANDMARK), 2 (ARTIFACT_PLAYER1), or 3 (ARTIFACT_PLAYER2)", nil
        end
        if (choiceId == 2 or choiceId == 3)
            and (artSlotId == nil or not safeCallBool(pPlayer, "HasAvailableGreatWorkSlot", artSlotId))
        then
            return false, "No available Artifact slot for choice " .. ARCHAEOLOGY_NAME_BY_ID[choiceId], nil
        end
        if choiceId == 3 then
            local p2Id = (pDigPlot.GetArchaeologyArtifactPlayer2 ~= nil and pDigPlot:GetArchaeologyArtifactPlayer2()) or -1
            local aTypeId = (pDigPlot.GetArchaeologyArtifactType ~= nil and pDigPlot:GetArchaeologyArtifactType()) or -1
            local aRow = (GameInfo ~= nil and GameInfo.GreatWorkArtifactClasses ~= nil)
                and GameInfo.GreatWorkArtifactClasses[aTypeId] or nil
            local aTypeName = (aRow ~= nil and aRow.Type) or ""
            if p2Id < 0 or aTypeName == "ARTIFACT_BARBARIAN_CAMP" or aTypeName == "ARTIFACT_ANCIENT_RUIN" then
                return false, "ARTIFACT_PLAYER2 is not available for this site", nil
            end
        end
    end

    -- 定位考古学家 unitIndex：入参 -> 弹窗捕获 -> 地块扫描 -> -1 兜底
    local resolvedUnitId = nil
    if isInteger(unitID) then
        resolvedUnitId = unitID
    elseif type(popupMeta) == "table" and isInteger(popupMeta.archaeology_unit_index) then
        resolvedUnitId = popupMeta.archaeology_unit_index
    elseif pDigPlot.GetNumUnits ~= nil and pDigPlot.GetUnit ~= nil then
        local n = pDigPlot:GetNumUnits() or 0
        for i = 0, n - 1 do
            local u = pDigPlot:GetUnit(i)
            if isUnitAlive(u) and u:GetOwner() == activePlayerID then
                local row = (GameInfo ~= nil and GameInfo.Units ~= nil) and GameInfo.Units[u:GetUnitType()] or nil
                if row ~= nil and row.Type == "UNIT_ARCHAEOLOGIST" then
                    resolvedUnitId = u:GetID()
                    break
                end
            end
        end
    end
    if resolvedUnitId == nil then
        resolvedUnitId = -1
    end

    if Network == nil or Network.SendArchaeologyChoice == nil then
        return false, "Network.SendArchaeologyChoice is unavailable", nil
    end

    Network.SendArchaeologyChoice(activePlayerID, resolvedUnitId, choiceId)
    tryCloseNativePopup("/InGame/ChooseArchaeologyPopup")

    debugLog(
        "ChooseArchaeologyAction dispatched plot=(" .. tostring(digX) .. "," .. tostring(digY)
            .. ") unit=" .. tostring(resolvedUnitId) .. " choice=" .. tostring(choiceId)
    )

    return true, nil, {
        settlementKind = "CHOOSE_ARCHAEOLOGY",
        activePlayerID = activePlayerID,
        actionType = "CHOOSE_ARCHAEOLOGY",
        plotX = digX,
        plotY = digY,
        unitId = resolvedUnitId,
        choiceId = choiceId,
        choiceName = ARCHAEOLOGY_NAME_BY_ID[choiceId],
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
end

-- -----------------------------------------------------------------------------
-- 向核心结算注册表注册 WP-C 6 类异步结算处理器
-- -----------------------------------------------------------------------------
local function isReligionActionApplied(pPlayer, ctx)
    if pPlayer == nil or type(ctx) ~= "table" then
        return false
    end
    if ctx.mode == "FOUND" then
        return safeCallBool(pPlayer, "HasCreatedReligion")
    end
    local countAfter = countReligionBeliefs(ctx.religionId)
    local countBefore = (type(ctx.beliefCountBefore) == "number") and ctx.beliefCountBefore or 0
    if countAfter > countBefore then
        return true
    end
    local blockingNow = readBlockingTypeName(ctx.activePlayerID)
    if ctx.mode == "ENHANCE" and blockingNow ~= "ENDTURN_BLOCKING_ENHANCE_RELIGION" and countBefore > 0 then
        return false
    end
    return false
end

local function readGreatPersonPendingCount(pPlayer, sourceKind)
    if pPlayer == nil then
        return 0
    end
    if sourceKind == "FREE" then
        return (pPlayer.GetNumFreeGreatPeople ~= nil and pPlayer:GetNumFreeGreatPeople()) or 0
    elseif sourceKind == "FAITH" then
        return (pPlayer.GetNumFaithGreatPeople ~= nil and pPlayer:GetNumFaithGreatPeople()) or 0
    elseif sourceKind == "MAYA" then
        return (pPlayer.GetNumMayaBoosts ~= nil and pPlayer:GetNumMayaBoosts()) or 0
    end
    return 0
end

local function isArchaeologyApplied(pPlayer, ctx)
    if pPlayer == nil or type(ctx) ~= "table" or pPlayer.GetNextDigCompletePlot == nil then
        return false
    end
    local ok, pNext = pcall(pPlayer.GetNextDigCompletePlot, pPlayer)
    if not ok then
        return false
    end
    if pNext == nil then
        return true
    end
    return (pNext:GetX() ~= ctx.plotX or pNext:GetY() ~= ctx.plotY)
end

Core.RegisterSettlementHandler("FOUND_PANTHEON", {
    isBusy = function(pPlayer, _)
        return not safeCallBool(pPlayer, "HasCreatedPantheon")
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = safeCallBool(pPlayer, "HasCreatedPantheon")
        local faithAfter = (pPlayer ~= nil and pPlayer.GetFaith ~= nil and pPlayer:GetFaith()) or ctx.faithBefore or 0
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Found pantheon did not apply before settlement timeout" or "Found pantheon did not apply") or nil,
            belief_id = ctx.beliefId,
            belief_type = ctx.beliefType,
            faith_before = ctx.faithBefore or 0,
            faith_after = faithAfter,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("RELIGION_ACTION", {
    isBusy = function(pPlayer, ctx)
        return not isReligionActionApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isReligionActionApplied(pPlayer, ctx)
        local relIdAfter = (pPlayer ~= nil and pPlayer.GetReligionCreatedByPlayer ~= nil and pPlayer:GetReligionCreatedByPlayer())
            or ctx.religionId or -1
        local countAfter = countReligionBeliefs(relIdAfter)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Religion action did not apply before settlement timeout" or "Religion action did not apply") or nil,
            mode = ctx.mode,
            religion_id = (isInteger(relIdAfter) and relIdAfter >= 0) and relIdAfter or nil,
            belief_count_before = ctx.beliefCountBefore or 0,
            belief_count_after = countAfter,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("FAITH_PURCHASE_PREF", {
    isBusy = function(pPlayer, ctx)
        if pPlayer == nil then
            return true
        end
        local curType = (pPlayer.GetFaithPurchaseType ~= nil and pPlayer:GetFaithPurchaseType()) or -1
        local curItem = (pPlayer.GetFaithPurchaseIndex ~= nil and pPlayer:GetFaithPurchaseIndex()) or -1
        return not (curType == ctx.targetTypeEnum and curItem == ctx.targetItemId)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local curType = (pPlayer ~= nil and pPlayer.GetFaithPurchaseType ~= nil and pPlayer:GetFaithPurchaseType()) or -1
        local curItem = (pPlayer ~= nil and pPlayer.GetFaithPurchaseIndex ~= nil and pPlayer:GetFaithPurchaseIndex()) or -1
        local applied = (curType == ctx.targetTypeEnum and curItem == ctx.targetItemId)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Faith purchase preference did not apply before settlement timeout" or "Faith purchase preference did not apply") or nil,
            purchase_type = ctx.purchaseType,
            item_id = ctx.targetItemId,
            item_type = ctx.targetItemType,
            current_type_after = curType,
            current_item_after = curItem,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("CHOOSE_IDEOLOGY", {
    isBusy = function(pPlayer, ctx)
        if pPlayer == nil then
            return true
        end
        local curId = (pPlayer.GetLateGamePolicyTree ~= nil and pPlayer:GetLateGamePolicyTree()) or -1
        return curId ~= ctx.expectedBranchId
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local curId = (pPlayer ~= nil and pPlayer.GetLateGamePolicyTree ~= nil and pPlayer:GetLateGamePolicyTree()) or -1
        local applied = (curId == ctx.expectedBranchId)
        local freeTenetsAfter = (pPlayer ~= nil and pPlayer.GetNumFreeTenets ~= nil and pPlayer:GetNumFreeTenets()) or 0
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Ideology choice did not apply before settlement timeout" or "Ideology choice did not apply") or nil,
            is_revolution = (ctx.isRevolution == true),
            ideology_branch_id = (isInteger(curId) and curId >= 0) and curId or nil,
            ideology_branch_type = applied and ctx.expectedBranchType or nil,
            free_tenets_after = freeTenetsAfter,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("CHOOSE_GREAT_PERSON", {
    isBusy = function(pPlayer, ctx)
        local curCnt = readGreatPersonPendingCount(pPlayer, ctx.sourceKind)
        return curCnt >= (ctx.countBefore or 0)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local curCnt = readGreatPersonPendingCount(pPlayer, ctx.sourceKind)
        local applied = curCnt < (ctx.countBefore or 0)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Great Person choice did not apply before settlement timeout" or "Great Person choice did not apply") or nil,
            source_kind = ctx.sourceKind,
            unit_id = ctx.unitId,
            unit_type = ctx.unitType,
            remaining_before = ctx.countBefore or 0,
            remaining_after = curCnt,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("CHOOSE_ARCHAEOLOGY", {
    isBusy = function(pPlayer, ctx)
        return not isArchaeologyApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isArchaeologyApplied(pPlayer, ctx)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Archaeology choice did not apply before settlement timeout" or "Archaeology choice did not apply") or nil,
            choice_id = ctx.choiceId,
            choice_name = ctx.choiceName,
            plot_x = ctx.plotX,
            plot_y = ctx.plotY,
            unit_id = ctx.unitId,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})
