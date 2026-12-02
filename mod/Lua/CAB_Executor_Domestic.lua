-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Domestic.lua
-- 职责：CAB_TaskExecutor 内政与回合阻塞写执行域（横向拆分域 4/6）。
--       承载科技研究（SetResearchTech）与社会政策/意识形态信条采纳
--       （AdoptPolicyOrBranch，含 1 级信条 l1Count < 7 槽位守卫），并向核心注册
--       SET_RESEARCH 与 ADOPT_POLICY 两类异步结算处理器；后续 WP-C 在此扩展
--       万神殿、创教强教、首次意识形态、自由/信仰伟人与考古发掘执行。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Domestic.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local debugLog = Core.debugLog
local isInteger = Core.isInteger
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local resolveGameInfoEntry = Core.resolveGameInfoEntry
local isGameOptionEnabled = Core.isGameOptionEnabled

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
