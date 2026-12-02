-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_Domestic.lua
-- 职责：CAB_Collector 内政与回合阻塞选项采集域（横向拆分域 4/6）。
--       承载科研选项（GetResearchOptions）、社会政策与意识形态（GetPolicyOptions）、
--       单位晋升选项（GetUnitPromotions），以及 WP-C 宗教全系统总览
--       （GetReligionOverview）与意识形态/伟人/考古特殊抉择（GetIdeologyAndSpecialChoices）。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_Domestic.lua must be loaded via CAB_InfoCollector.lua facade")
end

local makeErrorDto = Core.makeErrorDto
local isInteger = Core.isInteger
local trunc2 = Core.trunc2
local getMoveDenominator = Core.getMoveDenominator
local getMaxUnitHp = Core.getMaxUnitHp
local getMaxCityHp = Core.getMaxCityHp
local getMaxPlayers = Core.getMaxPlayers
local getCityAttackRange = Core.getCityAttackRange
local safeLocale = Core.safeLocale
local isValidAlivePlayer = Core.isValidAlivePlayer
local isUnitAlive = Core.isUnitAlive
local resolveUnitTypeStr = Core.resolveUnitTypeStr
local resolveBlockingTypeName = Core.resolveBlockingTypeName
local resolveRowType = Core.resolveRowType
local isTeamAtWarWithPlayer = Core.isTeamAtWarWithPlayer
local safeCallMethod = Core.safeCallMethod
local safeNumberMethod = Core.safeNumberMethod

-- -----------------------------------------------------------------------------
-- 第 6 节：三大回合硬阻塞选项查询主接口（M1Sub3 WP5 / D-08 增量扩充，F8 ~ F10）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：isGameOptionEnabled(optionName)
-- 做什么：安全查询 Game.IsOption(GameOptionTypes[optionName]) 是否开启。
-- 为什么：兼容测试桩或未定义某项游戏选项的场景，避免索引 nil 触发运行时错误。
-- 输入：optionName（GameOptionTypes 枚举键名字符串）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isGameOptionEnabled(optionName)
    if Game == nil or Game.IsOption == nil or GameOptionTypes == nil then
        return false
    end
    local optId = GameOptionTypes[optionName]
    if optId == nil then
        return false
    end
    local ok, res = pcall(Game.IsOption, optId)
    return ok and res == true
end

-- -----------------------------------------------------------------------------
-- 函数：readTechCost(pPlayer, pTeamTechs, techRow) / readTechProgress(...) / readTechTurnsLeft(...)
-- 做什么：参照官方 TechPanel.lua:72-73 与 TechPopup.lua:228-230 安全读取科技花费、进度与剩余回合。
-- 为什么：同时兼容 Player 快捷方法与 TeamTechs 原生方法，零跨调用缓存，异常安全兜底。
-- 输入：pPlayer、pTeamTechs、techRow（GameInfo.Technologies 行表）。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function readTechCost(pPlayer, pTeamTechs, techRow)
    local techId = techRow.ID
    if pPlayer ~= nil and pPlayer.GetResearchCost ~= nil then
        local ok, val = pcall(pPlayer.GetResearchCost, pPlayer, techId)
        if ok and type(val) == "number" then
            return val
        end
    end
    if pTeamTechs ~= nil and pTeamTechs.GetResearchCost ~= nil then
        local ok, val = pcall(pTeamTechs.GetResearchCost, pTeamTechs, techId)
        if ok and type(val) == "number" then
            return val
        end
    end
    return (type(techRow.Cost) == "number") and techRow.Cost or 0
end

local function readTechProgress(pPlayer, pTeamTechs, techId)
    if pPlayer ~= nil and pPlayer.GetResearchProgress ~= nil then
        local ok, val = pcall(pPlayer.GetResearchProgress, pPlayer, techId)
        if ok and type(val) == "number" then
            return val
        end
    end
    if pTeamTechs ~= nil and pTeamTechs.GetResearchProgress ~= nil then
        local ok, val = pcall(pTeamTechs.GetResearchProgress, pTeamTechs, techId)
        if ok and type(val) == "number" then
            return val
        end
    end
    return 0
end

local function readTechTurnsLeft(pPlayer, techId)
    if pPlayer ~= nil and pPlayer.GetResearchTurnsLeft ~= nil then
        local ok, val = pcall(pPlayer.GetResearchTurnsLeft, pPlayer, techId, true)
        if ok and type(val) == "number" then
            return val
        end
    end
    return 0
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetResearchOptions(activePlayerID)  [F8]
-- 做什么：采集当前存活玩家的科研状态与全部合法可选科技（含常规研究与免费科技），
--         供智能体处理 ENDTURN_BLOCKING_RESEARCH 与 ENDTURN_BLOCKING_FREE_TECH。
-- 为什么：
--   1. 参照官方 TechPopup.lua:122-147 与 TechTree.lua:579-696，严格校验
--      GAMEOPTION_NO_SCIENCE、pPlayer:CanResearch(techID)，并在 GetNumFreeTechs() > 0
--      时追加 pPlayer:CanResearchForFree(techID) 过滤；
--   2. 纯只读、零 UI 选区副作用、零跨调用缓存，可安全在 AI 回合白名单放行。
-- 输入：activePlayerID（当前玩家 ID）。
-- 输出：ResearchOptionsDTO 表（带 __is_object = true）；非法/非存活玩家返回错误表。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetResearchOptions(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local pTeamTechs = (pActiveTeam ~= nil and pActiveTeam.GetTeamTechs ~= nil) and pActiveTeam:GetTeamTechs() or nil

    local scienceDisabled = isGameOptionEnabled("GAMEOPTION_NO_SCIENCE")
    local sciencePerTurn = (pPlayer.GetScience ~= nil and pPlayer:GetScience()) or 0
    local overflowResearch = (pPlayer.GetOverflowResearch ~= nil and pPlayer:GetOverflowResearch()) or 0
    local freeTechs = (pPlayer.GetNumFreeTechs ~= nil and pPlayer:GetNumFreeTechs()) or 0
    local currTechId = (pPlayer.GetCurrentResearch ~= nil and pPlayer:GetCurrentResearch()) or -1

    local currentResearch = nil
    if type(currTechId) == "number" and currTechId >= 0 and GameInfo ~= nil and GameInfo.Technologies ~= nil then
        local currRow = GameInfo.Technologies[currTechId]
        if currRow ~= nil and currRow.Type ~= nil and currRow.Type ~= "" then
            currentResearch = {
                __is_object = true,
                tech_id = currTechId,
                tech_type = currRow.Type,
                name = safeLocale(currRow.Description or currRow.Type),
                era = currRow.Era or "",
                cost = readTechCost(pPlayer, pTeamTechs, currRow),
                progress = readTechProgress(pPlayer, pTeamTechs, currTechId),
                turns_left = readTechTurnsLeft(pPlayer, currTechId),
            }
        end
    end

    local availableTechs = {}
    local researchedTechs = {}

    if GameInfo ~= nil and GameInfo.Technologies ~= nil then
        for tech in GameInfo.Technologies() do
            if tech ~= nil and tech.ID ~= nil and tech.Type ~= nil and tech.Type ~= "" then
                local techId = tech.ID
                local hasTech = false
                if pTeamTechs ~= nil and pTeamTechs.HasTech ~= nil then
                    local okHas, resHas = pcall(pTeamTechs.HasTech, pTeamTechs, techId)
                    hasTech = (okHas and resHas == true)
                end
                if hasTech then
                    table.insert(researchedTechs, tech.Type)
                end

                if (not scienceDisabled) and pPlayer.CanResearch ~= nil then
                    local okCan, canRes = pcall(pPlayer.CanResearch, pPlayer, techId)
                    if okCan and canRes == true then
                        local eligible = true
                        if freeTechs > 0 and pPlayer.CanResearchForFree ~= nil then
                            local okFree, canFree = pcall(pPlayer.CanResearchForFree, pPlayer, techId)
                            eligible = (okFree and canFree == true)
                        end
                        if eligible then
                            table.insert(availableTechs, {
                                __is_object = true,
                                tech_id = techId,
                                tech_type = tech.Type,
                                name = safeLocale(tech.Description or tech.Type),
                                era = tech.Era or "",
                                cost = readTechCost(pPlayer, pTeamTechs, tech),
                                progress = readTechProgress(pPlayer, pTeamTechs, techId),
                                turns_left = readTechTurnsLeft(pPlayer, techId),
                                is_current = (currTechId == techId),
                                grid_x = tech.GridX or 0,
                                grid_y = tech.GridY or 0,
                            })
                        end
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        science_disabled = scienceDisabled,
        science_per_turn = sciencePerTurn,
        overflow_research = overflowResearch,
        free_techs_available = freeTechs,
        is_free_tech_pending = (freeTechs > 0),
        current_research = currentResearch,
        available_techs = availableTechs,
        researched_techs = researchedTechs,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetPolicyOptions(activePlayerID)  [F9]
-- 做什么：采集当前存活玩家的社会政策文化余额、下一次政策花费、免费政策/信条数、
--         9 大常规政策分支状态、当前可开启分支、当前可采纳政策（含已选意识形态信条）与已采纳清单。
-- 为什么：
--   1. 严格参照官方 SocialPolicyPopup.lua:155, 234-655, 795：使用原生 CanUnlockPolicyBranch(branchID)
--      校验分支开启，使用 CanAdoptPolicy(policyID) 校验政策采纳，过滤 PolicyBranchType == nil 的
--      自动赠予开/关门政策，并按 GetNumCities() > 0 守卫无城阶段；
--   2. 纯只读、零 UI 选区副作用、零跨调用缓存，可安全在 AI 回合白名单放行。
-- 输入：activePlayerID（当前玩家 ID）。
-- 输出：PolicyOptionsDTO 表（带 __is_object = true）；非法/非存活玩家返回错误表。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetPolicyOptions(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local currentEra = (pActiveTeam ~= nil and pActiveTeam.GetCurrentEra ~= nil and pActiveTeam:GetCurrentEra()) or 0

    local policiesDisabled = isGameOptionEnabled("GAMEOPTION_NO_POLICIES")
    local religionDisabled = isGameOptionEnabled("GAMEOPTION_NO_RELIGION")

    local culture = (pPlayer.GetJONSCulture ~= nil and pPlayer:GetJONSCulture()) or 0
    local culturePerTurn = (pPlayer.GetTotalJONSCulturePerTurn ~= nil and pPlayer:GetTotalJONSCulturePerTurn()) or 0
    local nextPolicyCost = (pPlayer.GetNextPolicyCost ~= nil and pPlayer:GetNextPolicyCost()) or 0
    local freePolicies = (pPlayer.GetNumFreePolicies ~= nil and pPlayer:GetNumFreePolicies()) or 0
    local freeTenets = (pPlayer.GetNumFreeTenets ~= nil and pPlayer:GetNumFreeTenets()) or 0
    local numCities = (pPlayer.GetNumCities ~= nil and pPlayer:GetNumCities()) or 0

    local ideologyBranchId = (pPlayer.GetLateGamePolicyTree ~= nil and pPlayer:GetLateGamePolicyTree()) or -1
    local ideologyBranchType = nil
    if type(ideologyBranchId) == "number" and ideologyBranchId >= 0
        and GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil
    then
        local iRow = GameInfo.PolicyBranchTypes[ideologyBranchId]
        if iRow ~= nil and iRow.Type ~= nil and iRow.Type ~= "" then
            ideologyBranchType = iRow.Type
        end
    else
        ideologyBranchId = -1
    end

    local policyBranches = {}
    local unlockableBranches = {}

    if GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil then
        for branch in GameInfo.PolicyBranchTypes() do
            if branch ~= nil and branch.ID ~= nil and branch.Type ~= nil and branch.Type ~= ""
                and branch.PurchaseByLevel ~= true
            then
                local branchId = branch.ID
                local unlocked = (pPlayer.IsPolicyBranchUnlocked ~= nil and pPlayer:IsPolicyBranchUnlocked(branchId) == true) or false
                local finished = (pPlayer.IsPolicyBranchFinished ~= nil and pPlayer:IsPolicyBranchFinished(branchId) == true) or false
                local blocked = (pPlayer.IsPolicyBranchBlocked ~= nil and pPlayer:IsPolicyBranchBlocked(branchId) == true) or false

                local eraPrereq = (type(branch.EraPrereq) == "string" and branch.EraPrereq ~= "") and branch.EraPrereq or nil
                local eraMet = true
                if eraPrereq ~= nil and GameInfoTypes ~= nil and type(GameInfoTypes[eraPrereq]) == "number" then
                    eraMet = (currentEra >= GameInfoTypes[eraPrereq])
                end

                local lockedByReligion = (branch.LockedWithoutReligion == true and religionDisabled)
                local canUnlockNow = false
                if (not policiesDisabled) and numCities > 0 and (not unlocked) and (not blocked)
                    and (not lockedByReligion) and pPlayer.CanUnlockPolicyBranch ~= nil
                then
                    local okU, resU = pcall(pPlayer.CanUnlockPolicyBranch, pPlayer, branchId)
                    canUnlockNow = (okU and resU == true)
                end

                table.insert(policyBranches, {
                    __is_object = true,
                    branch_id = branchId,
                    branch_type = branch.Type,
                    name = safeLocale(branch.Description or branch.Type),
                    era_prereq = eraPrereq,
                    era_met = eraMet,
                    unlocked = unlocked,
                    finished = finished,
                    blocked = blocked,
                    can_unlock_now = canUnlockNow,
                })

                if canUnlockNow then
                    table.insert(unlockableBranches, {
                        __is_object = true,
                        branch_id = branchId,
                        branch_type = branch.Type,
                        name = safeLocale(branch.Description or branch.Type),
                        help = safeLocale(branch.Help or branch.Description or branch.Type),
                    })
                end
            end
        end
    end

    local adoptablePolicies = {}
    local adoptedPolicies = {}
    local addedAdoptableIds = {}

    if GameInfo ~= nil and GameInfo.Policies ~= nil then
        for policy in GameInfo.Policies() do
            if policy ~= nil and policy.ID ~= nil and policy.Type ~= nil and policy.Type ~= ""
                and type(policy.PolicyBranchType) == "string" and policy.PolicyBranchType ~= ""
            then
                local policyId = policy.ID
                local owned = (pPlayer.HasPolicy ~= nil and pPlayer:HasPolicy(policyId) == true) or false
                if owned then
                    table.insert(adoptedPolicies, policy.Type)
                elseif (not policiesDisabled) and numCities > 0 then
                    local branchRow = (GameInfo.PolicyBranchTypes ~= nil)
                        and GameInfo.PolicyBranchTypes[policy.PolicyBranchType] or nil
                    local isIdeologyPolicy = (branchRow ~= nil and branchRow.PurchaseByLevel == true)
                    if not isIdeologyPolicy then
                        local blocked = (pPlayer.IsPolicyBlocked ~= nil and pPlayer:IsPolicyBlocked(policyId) == true) or false
                        if (not blocked) and pPlayer.CanAdoptPolicy ~= nil then
                            local okA, resA = pcall(pPlayer.CanAdoptPolicy, pPlayer, policyId)
                            if okA and resA == true then
                                addedAdoptableIds[policyId] = true
                                table.insert(adoptablePolicies, {
                                    __is_object = true,
                                    policy_id = policyId,
                                    policy_type = policy.Type,
                                    name = safeLocale(policy.Description or policy.Type),
                                    branch_type = policy.PolicyBranchType,
                                    is_tenet = false,
                                    level = 0,
                                    help = safeLocale(policy.Help or ""),
                                })
                            end
                        end
                    end
                end
            end
        end
    end

    -- 已选定后期意识形态且具备采纳资源时，按 SocialPolicyPopup.lua:551-655, 795 枚举当前可采纳信条
    local hasTenetBudget = (freePolicies > 0 or freeTenets > 0 or culture >= nextPolicyCost)
    if ideologyBranchId >= 0 and (not policiesDisabled) and numCities > 0
        and hasTenetBudget and pPlayer.GetAvailableTenets ~= nil
        and GameInfo ~= nil and GameInfo.Policies ~= nil
    then
        local slotOpen = { [1] = true, [2] = true, [3] = true }
        if pPlayer.GetTenet ~= nil then
            local l1Count, l2Count, l3Count = 0, 0, 0
            for idx = 1, 7 do
                local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyBranchId, 1, idx)
                if okT and type(tid) == "number" and tid >= 0 then
                    l1Count = l1Count + 1
                end
            end
            for idx = 1, 4 do
                local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyBranchId, 2, idx)
                if okT and type(tid) == "number" and tid >= 0 then
                    l2Count = l2Count + 1
                end
            end
            for idx = 1, 3 do
                local okT, tid = pcall(pPlayer.GetTenet, pPlayer, ideologyBranchId, 3, idx)
                if okT and type(tid) == "number" and tid >= 0 then
                    l3Count = l3Count + 1
                end
            end
            slotOpen[1] = (l1Count < 7)
            slotOpen[2] = (l2Count < 4) and (l1Count >= l2Count + 2)
            slotOpen[3] = (l3Count < 3) and (l2Count >= l3Count + 2)
        end

        for lvl = 1, 3 do
            if slotOpen[lvl] then
                local okList, tenetList = pcall(pPlayer.GetAvailableTenets, pPlayer, lvl)
                if okList and type(tenetList) == "table" then
                    for _, tenetId in ipairs(tenetList) do
                        if type(tenetId) == "number" and tenetId >= 0 and not addedAdoptableIds[tenetId] then
                            local owned = (pPlayer.HasPolicy ~= nil and pPlayer:HasPolicy(tenetId) == true) or false
                            local tenetRow = GameInfo.Policies[tenetId]
                            if (not owned) and tenetRow ~= nil and tenetRow.Type ~= nil and tenetRow.Type ~= "" then
                                addedAdoptableIds[tenetId] = true
                                table.insert(adoptablePolicies, {
                                    __is_object = true,
                                    policy_id = tenetId,
                                    policy_type = tenetRow.Type,
                                    name = safeLocale(tenetRow.Description or tenetRow.Type),
                                    branch_type = tenetRow.PolicyBranchType or ideologyBranchType or "",
                                    is_tenet = true,
                                    level = lvl,
                                    help = safeLocale(tenetRow.Help or ""),
                                })
                            end
                        end
                    end
                end
            end
        end
    end

    local canAdoptNow = (not policiesDisabled)
        and numCities > 0
        and (freePolicies > 0 or culture >= nextPolicyCost or (ideologyBranchId >= 0 and freeTenets > 0))

    return {
        __is_object = true,
        policies_disabled = policiesDisabled,
        culture = culture,
        culture_per_turn = culturePerTurn,
        next_policy_cost = nextPolicyCost,
        free_policies = freePolicies,
        free_tenets = freeTenets,
        num_cities = numCities,
        can_adopt_now = canAdoptNow,
        ideology_branch_id = (ideologyBranchId >= 0) and ideologyBranchId or nil,
        ideology_branch_type = ideologyBranchType,
        policy_branches = policyBranches,
        unlockable_branches = unlockableBranches,
        adoptable_policies = adoptablePolicies,
        adopted_policies = adoptedPolicies,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetUnitPromotions(activePlayerID, unitID)  [F10]
-- 做什么：采集指定己方存活单位的经验、等级、晋升就绪态、已获得晋升与当前可获取晋升清单，
--         供智能体处理 ENDTURN_BLOCKING_UNIT_PROMOTION。
-- 为什么：
--   1. 直接调用 CvGameCore_Expansion2.dll 原生 Unit 只读方法（IsPromotionReady / CanPromote /
--      CanAcquirePromotion / IsHasPromotion / GetExperience / ExperienceNeeded / GetLevel），
--      全程零 UI.SelectUnit 选区副作用，因此可安全纳入 AI 回合只读白名单；
--   2. 严格区分常规晋升与 InstaHeal 立即回血晋升（满血单位不展示 InstaHeal），零缓存。
-- 输入：activePlayerID（当前存活玩家 ID）、unitID（己方单位整数 ID）。
-- 输出：UnitPromotionsDTO 表（带 __is_object = true）；非法/死亡/非己方单位返回错误表。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetUnitPromotions(activePlayerID, unitID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if not isInteger(unitID) then
        return makeErrorDto("Invalid unit ID: " .. tostring(unitID))
    end

    local pUnit = pPlayer:GetUnitByID(unitID)
    if not isUnitAlive(pUnit) or pUnit:GetOwner() ~= activePlayerID then
        return makeErrorDto("Unit not found or dead: " .. tostring(unitID))
    end

    local maxHp = getMaxUnitHp(pUnit)
    local damage = pUnit:GetDamage() or 0
    local hp = math.max(0, maxHp - damage)
    local level = (pUnit.GetLevel ~= nil and pUnit:GetLevel()) or 1
    local xp = (pUnit.GetExperience ~= nil and pUnit:GetExperience()) or 0
    local xpNeeded = (pUnit.ExperienceNeeded ~= nil and pUnit:ExperienceNeeded()) or 0

    local isReady = false
    if pUnit.IsPromotionReady ~= nil then
        local okR, resR = pcall(pUnit.IsPromotionReady, pUnit)
        isReady = (okR and resR == true)
    end

    local canPromote = isReady
    if pUnit.CanPromote ~= nil then
        local okP, resP = pcall(pUnit.CanPromote, pUnit)
        if okP then
            canPromote = (resP == true)
        end
    end

    local earnedPromotions = {}
    local availablePromotions = {}

    if GameInfo ~= nil and GameInfo.UnitPromotions ~= nil then
        for promo in GameInfo.UnitPromotions() do
            if promo ~= nil and promo.ID ~= nil and promo.Type ~= nil and promo.Type ~= "" then
                local promoId = promo.ID
                local hasPromo = false
                if pUnit.IsHasPromotion ~= nil then
                    local okH, resH = pcall(pUnit.IsHasPromotion, pUnit, promoId)
                    hasPromo = (okH and resH == true)
                end

                if hasPromo then
                    table.insert(earnedPromotions, {
                        __is_object = true,
                        promotion_id = promoId,
                        promotion_type = promo.Type,
                        name = safeLocale(promo.Description or promo.Type),
                        help = safeLocale(promo.Help or ""),
                    })
                end

                if isReady and promo.CannotBeChosen ~= true and pUnit.CanAcquirePromotion ~= nil then
                    local okAcq, canAcq = pcall(pUnit.CanAcquirePromotion, pUnit, promoId)
                    if okAcq and canAcq == true then
                        local isInstaHeal = (promo.InstaHeal == true)
                        if (not isInstaHeal) or damage > 0 then
                            table.insert(availablePromotions, {
                                __is_object = true,
                                promotion_id = promoId,
                                promotion_type = promo.Type,
                                name = safeLocale(promo.Description or promo.Type),
                                help = safeLocale(promo.Help or ""),
                                is_insta_heal = isInstaHeal,
                            })
                        end
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        unit_id = pUnit:GetID(),
        unit_type = resolveUnitTypeStr(pUnit:GetUnitType()),
        name = safeLocale(pUnit:GetName()),
        hp = hp,
        max_hp = maxHp,
        level = level,
        experience = xp,
        experience_needed = xpNeeded,
        is_promotion_ready = isReady,
        can_promote = canPromote,
        earned_promotions = earnedPromotions,
        available_promotions = availablePromotions,
    }
end

-- -----------------------------------------------------------------------------
-- 第 7 节：宗教全系统、意识形态与非议会类特殊抉择查询（WP-C 新增）
-- -----------------------------------------------------------------------------

-- 宗教类回合阻塞枚举集合（用于 GetReligionOverview 标记 current_religion_blocking）
local RELIGION_BLOCKING_SET = {
    ENDTURN_BLOCKING_FOUND_PANTHEON = true,
    ENDTURN_BLOCKING_FOUND_RELIGION = true,
    ENDTURN_BLOCKING_ENHANCE_RELIGION = true,
    ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF = true,
}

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

-- -----------------------------------------------------------------------------
-- 函数：resolveBeliefCategory(beliefRow) / serializeBeliefRow(beliefId)
-- 做什么：将 GameInfo.Beliefs 条目序列化为标准信条 DTO（含类别标签）。
-- 为什么：宗教总览、已选信条与 5 类候选信条池共用同一结构，确保字段一致。
-- 输入：beliefId（整数 ID）。
-- 输出：BeliefDTO 表或 nil。
-- -----------------------------------------------------------------------------
local function resolveBeliefCategory(beliefRow)
    if type(beliefRow) ~= "table" then
        return "UNKNOWN"
    end
    if beliefRow.Pantheon == true then
        return "PANTHEON"
    elseif beliefRow.Founder == true then
        return "FOUNDER"
    elseif beliefRow.Follower == true then
        return "FOLLOWER"
    elseif beliefRow.Enhancer == true then
        return "ENHANCER"
    elseif beliefRow.Reformation == true then
        return "REFORMATION"
    end
    return "UNKNOWN"
end

local function serializeBeliefRow(beliefId)
    if not isInteger(beliefId) or beliefId < 0 then
        return nil
    end
    if GameInfo == nil or GameInfo.Beliefs == nil then
        return nil
    end
    local row = GameInfo.Beliefs[beliefId]
    if row == nil or row.Type == nil or row.Type == "" then
        return nil
    end
    return {
        __is_object = true,
        belief_id = beliefId,
        belief_type = row.Type,
        category = resolveBeliefCategory(row),
        name = safeLocale(row.ShortDescription or row.Description or row.Type),
        description = safeLocale(row.Description or ""),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectBeliefPool(gameMethodName)
-- 做什么：安全调用 Game[gameMethodName]() 获取当前可选信条 ID 列表并序列化。
-- 为什么：统一封装 5 个引擎信条池查询，防止单方法缺失或返回 nil 触发异常。
-- 输入：gameMethodName（如 "GetAvailablePantheonBeliefs"）。
-- 输出：BeliefDTO 数组。
-- -----------------------------------------------------------------------------
local function collectBeliefPool(gameMethodName)
    local out = {}
    if Game == nil or type(Game[gameMethodName]) ~= "function" then
        return out
    end
    local ok, list = pcall(Game[gameMethodName])
    if not ok or type(list) ~= "table" then
        return out
    end
    for _, beliefId in ipairs(list) do
        local dto = serializeBeliefRow(beliefId)
        if dto ~= nil then
            table.insert(out, dto)
        end
    end
    return out
end

-- -----------------------------------------------------------------------------
-- 函数：resolveReligionTypeStr(religionId) / resolveReligionName(religionId)
-- 做什么：安全解析宗教整数 ID 对应的 Type 字符串与本地化显示名（含自定义宗教名）。
-- 为什么：Game.GetReligionName 优先返回玩家自定义名，无此接口或失败时回退 GameInfo。
-- 输入：religionId（整数 ID）。
-- 输出：string 或 nil。
-- -----------------------------------------------------------------------------
local function resolveReligionTypeStr(religionId)
    if not isInteger(religionId) or religionId < 0 then
        return nil
    end
    return resolveRowType(GameInfo and GameInfo.Religions, religionId)
end

local function resolveReligionName(religionId)
    if not isInteger(religionId) or religionId < 0 then
        return nil
    end
    if Game ~= nil and type(Game.GetReligionName) == "function" then
        local ok, rawName = pcall(Game.GetReligionName, religionId)
        if ok and type(rawName) == "string" and rawName ~= "" then
            return safeLocale(rawName)
        end
    end
    if GameInfo ~= nil and GameInfo.Religions ~= nil then
        local row = GameInfo.Religions[religionId]
        if row ~= nil then
            return safeLocale(row.Description or row.Type)
        end
    end
    return tostring(religionId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveFaithPurchaseTypeName(typeId)
-- 做什么：将 FaithPurchaseTypes 枚举值映射为可读字符串名称。
-- 为什么：便于外部智能体直接识别当前自动信仰购买配置。
-- 输入：typeId（整数或 nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveFaithPurchaseTypeName(typeId)
    if FaithPurchaseTypes ~= nil then
        if typeId == FaithPurchaseTypes.NO_AUTOMATIC_FAITH_PURCHASE then
            return "NO_AUTOMATIC_FAITH_PURCHASE"
        elseif typeId == FaithPurchaseTypes.FAITH_PURCHASE_SAVE_PROPHET then
            return "FAITH_PURCHASE_SAVE_PROPHET"
        elseif typeId == FaithPurchaseTypes.FAITH_PURCHASE_UNIT then
            return "FAITH_PURCHASE_UNIT"
        elseif typeId == FaithPurchaseTypes.FAITH_PURCHASE_BUILDING then
            return "FAITH_PURCHASE_BUILDING"
        end
    end
    return "NO_AUTOMATIC_FAITH_PURCHASE"
end

-- -----------------------------------------------------------------------------
-- 函数：collectAvailableFaithPurchaseOptions(pPlayer)
-- 做什么：参照官方 ReligionOverview.lua:389-417 枚举当前合法的自动信仰购买选项。
-- 为什么：确保外部智能体仅能选择引擎允许的自动购买偏好（停用/存先知/购单位/购建筑）。
-- 输入：pPlayer（当前存活玩家对象）。
-- 输出：选项 DTO 数组。
-- -----------------------------------------------------------------------------
local function collectAvailableFaithPurchaseOptions(pPlayer)
    local options = {}
    local noAutoId = (FaithPurchaseTypes and FaithPurchaseTypes.NO_AUTOMATIC_FAITH_PURCHASE) or 0
    local saveProphetId = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_SAVE_PROPHET) or 1
    local unitTypeId = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_UNIT) or 2
    local buildingTypeId = (FaithPurchaseTypes and FaithPurchaseTypes.FAITH_PURCHASE_BUILDING) or 3

    table.insert(options, {
        __is_object = true,
        purchase_type = "NONE",
        type_id = noAutoId,
        item_id = 0,
        item_type = nil,
        name = "No automatic faith purchase",
        faith_cost = 0,
    })

    local pantheonId = (ReligionTypes and ReligionTypes.RELIGION_PANTHEON) or 0
    local playerRelId = safeNumberMethod(pPlayer, "GetReligionCreatedByPlayer", -1)
    local stillToFound = (Game ~= nil and type(Game.GetNumReligionsStillToFound) == "function")
        and (select(2, pcall(Game.GetNumReligionsStillToFound)) or 0) or 0
    local industrialEraId = (GameInfo ~= nil and GameInfo.Eras ~= nil and GameInfo.Eras["ERA_INDUSTRIAL"] ~= nil)
        and GameInfo.Eras["ERA_INDUSTRIAL"].ID or nil
    local playerEra = safeNumberMethod(pPlayer, "GetCurrentEra", 0)

    if (playerRelId > pantheonId or stillToFound > 0)
        and (industrialEraId == nil or playerEra < industrialEraId)
    then
        table.insert(options, {
            __is_object = true,
            purchase_type = "SAVE_PROPHET",
            type_id = saveProphetId,
            item_id = 0,
            item_type = nil,
            name = "Save for Great Prophet",
            faith_cost = safeNumberMethod(pPlayer, "GetMinimumFaithNextGreatProphet", 0),
        })
    end

    local pCapital = select(2, safeCallMethod(pPlayer, "GetCapitalCity"))
    local faithYieldId = (YieldTypes and YieldTypes.YIELD_FAITH) or 5
    if pCapital ~= nil then
        if GameInfo ~= nil and GameInfo.Units ~= nil then
            for unit in GameInfo.Units() do
                if unit ~= nil and isInteger(unit.ID) and type(unit.Type) == "string" and unit.Type ~= "" then
                    local okCost, faithCost = safeCallMethod(pCapital, "GetUnitFaithPurchaseCost", unit.ID, true)
                    if okCost and type(faithCost) == "number" and faithCost > 0 then
                        local okAny, canAny = safeCallMethod(
                            pPlayer, "IsCanPurchaseAnyCity", false, true, unit.ID, -1, faithYieldId
                        )
                        local okPass, passCheck = safeCallMethod(pPlayer, "DoesUnitPassFaithPurchaseCheck", unit.ID)
                        if okAny and canAny == true and (not okPass or passCheck == true) then
                            table.insert(options, {
                                __is_object = true,
                                purchase_type = "UNIT",
                                type_id = unitTypeId,
                                item_id = unit.ID,
                                item_type = unit.Type,
                                name = safeLocale(unit.Description or unit.Type),
                                faith_cost = faithCost,
                            })
                        end
                    end
                end
            end
        end

        if GameInfo ~= nil and GameInfo.Buildings ~= nil then
            for bld in GameInfo.Buildings() do
                if bld ~= nil and isInteger(bld.ID) and type(bld.Type) == "string" and bld.Type ~= "" then
                    local okCost, faithCost = safeCallMethod(pCapital, "GetBuildingFaithPurchaseCost", bld.ID)
                    if okCost and type(faithCost) == "number" and faithCost > 0 then
                        local okAny, canAny = safeCallMethod(
                            pPlayer, "IsCanPurchaseAnyCity", false, true, -1, bld.ID, faithYieldId
                        )
                        if okAny and canAny == true then
                            table.insert(options, {
                                __is_object = true,
                                purchase_type = "BUILDING",
                                type_id = buildingTypeId,
                                item_id = bld.ID,
                                item_type = bld.Type,
                                name = safeLocale(bld.Description or bld.Type),
                                faith_cost = faithCost,
                            })
                        end
                    end
                end
            end
        end
    end

    return options
end

-- -----------------------------------------------------------------------------
-- 函数：collectCityReligionEntry(pCity, religionScanIds)
-- 做什么：采集单座城市的多数宗教、圣城态及各宗教信徒数与每回合压力明细。
-- 为什么：严格对齐官方 InfoTooltipInclude.lua:1237-1282，使用 GetReligiousMajority /
--         GetNumFollowers / GetPressurePerTurn，避免暴露迷雾外城市的动态状态。
-- 输入：pCity（城市对象）、religionScanIds（需扫描的宗教 ID 列表，含万神殿及全部已创宗教）。
-- 输出：CityReligionDTO 表。
-- -----------------------------------------------------------------------------
local function collectCityReligionEntry(pCity, religionScanIds)
    local majRelId = safeNumberMethod(pCity, "GetReligiousMajority", -1)
    local okHoly, isHoly = safeCallMethod(pCity, "IsHolyCityAnyReligion")
    local followers = {}

    for _, relId in ipairs(religionScanIds) do
        local numFollowers = safeNumberMethod(pCity, "GetNumFollowers", 0, relId)
        local pressure = 0
        local tradeRoutePressureCount = 0
        if pCity.GetPressurePerTurn ~= nil then
            local okP, pVal, trCount = pcall(pCity.GetPressurePerTurn, pCity, relId)
            if okP then
                if type(pVal) == "number" then
                    pressure = pVal
                end
                if type(trCount) == "number" then
                    tradeRoutePressureCount = trCount
                end
            end
        end
        if numFollowers > 0 or pressure > 0 then
            table.insert(followers, {
                __is_object = true,
                religion_id = relId,
                religion_type = resolveReligionTypeStr(relId),
                religion_name = resolveReligionName(relId),
                followers = numFollowers,
                pressure_per_turn = pressure,
                trade_routes_adding_pressure = tradeRoutePressureCount,
            })
        end
    end

    return {
        __is_object = true,
        city_id = pCity:GetID(),
        owner_id = pCity:GetOwner(),
        name = safeLocale(pCity:GetName()),
        x = pCity:GetX(),
        y = pCity:GetY(),
        population = safeNumberMethod(pCity, "GetPopulation", 0),
        is_holy_city = (okHoly and isHoly == true),
        majority_religion_id = (majRelId >= 0) and majRelId or nil,
        majority_religion_type = (majRelId >= 0) and resolveReligionTypeStr(majRelId) or nil,
        followers = followers,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetReligionOverview(activePlayerID)  [WP-C]
-- 做什么：采集完整宗教态势，包含信仰产出分项、大预言家/万神殿阈值、己方万神殿与宗教、
--         自动信仰购买偏好及可选池、全球宗教列表（未遇文明按迷雾匿名）、剩余可选宗教图标、
--         己方与当前可见他国城市的信徒/压力分布、以及 5 类待选信条池。
-- 为什么：
--   1. 落实 WP-0 避坑定论：引擎无 Game.GetAvailableReligions()，遍历 GameInfo.Religions()
--      排除 RELIGION_PANTHEON 与已创立宗教集合；
--   2. 严守战争迷雾红线：未遇文明不暴露创始人 ID/名称与圣城坐标，他国城市仅 IsVisible 导出；
--   3. 纯只读、零选区副作用、零跨调用缓存，安全纳入 AI 回合白名单。
-- 输入：activePlayerID（当前玩家 ID）。
-- 输出：ReligionOverviewDTO 表（带 __is_object = true）。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetReligionOverview(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local religionDisabled = isGameOptionEnabled("GAMEOPTION_NO_RELIGION")

    -- 1. 信仰余额、产出分项与关键阈值
    local faith = safeNumberMethod(pPlayer, "GetFaith", 0)
    local faithPerTurn = safeNumberMethod(pPlayer, "GetTotalFaithPerTurn", 0)
    local faithFromCities = safeNumberMethod(pPlayer, "GetFaithPerTurnFromCities", 0)
    local faithFromMinors = safeNumberMethod(pPlayer, "GetFaithPerTurnFromMinorCivs", 0)
    local faithFromReligion = safeNumberMethod(pPlayer, "GetFaithPerTurnFromReligion", 0)
    local minFaithPantheon = (Game ~= nil and type(Game.GetMinimumFaithNextPantheon) == "function")
        and (select(2, pcall(Game.GetMinimumFaithNextPantheon)) or 0) or 0
    local minFaithProphet = safeNumberMethod(pPlayer, "GetMinimumFaithNextGreatProphet", 0)
    local religionsStillToFound = (Game ~= nil and type(Game.GetNumReligionsStillToFound) == "function")
        and (select(2, pcall(Game.GetNumReligionsStillToFound)) or 0) or 0

    -- 2. 己方万神殿、宗教与圣城态
    local okPanNow, canCreatePantheonNow = safeCallMethod(pPlayer, "CanCreatePantheon", true)
    local okPanEver, canCreatePantheonEver = safeCallMethod(pPlayer, "CanCreatePantheon", false)
    local okHasPan, hasCreatedPantheon = safeCallMethod(pPlayer, "HasCreatedPantheon")
    local okHasRel, hasCreatedReligion = safeCallMethod(pPlayer, "HasCreatedReligion")
    local okByz, isByzantineBonus = safeCallMethod(pPlayer, "IsTraitBonusReligiousBelief")

    local pantheonBeliefId = safeNumberMethod(pPlayer, "GetBeliefInPantheon", -1)
    local pantheonBeliefDto = (hasCreatedPantheon == true) and serializeBeliefRow(pantheonBeliefId) or nil

    local playerReligionId = -1
    local playerReligionType = nil
    local playerReligionName = nil
    local hasEnhancedReligion = false
    local holyCityDto = nil
    local playerBeliefs = {}

    if okHasRel and hasCreatedReligion == true then
        playerReligionId = safeNumberMethod(pPlayer, "GetReligionCreatedByPlayer", -1)
        if playerReligionId >= 0 then
            playerReligionType = resolveReligionTypeStr(playerReligionId)
            playerReligionName = resolveReligionName(playerReligionId)
            if Game ~= nil and type(Game.GetBeliefsInReligion) == "function" then
                local okB, bList = pcall(Game.GetBeliefsInReligion, playerReligionId)
                if okB and type(bList) == "table" then
                    for _, bId in ipairs(bList) do
                        local bDto = serializeBeliefRow(bId)
                        if bDto ~= nil then
                            table.insert(playerBeliefs, bDto)
                            if bDto.category == "ENHANCER" then
                                hasEnhancedReligion = true
                            end
                        end
                    end
                end
            end
            if Game ~= nil and type(Game.GetHolyCityForReligion) == "function" then
                local okH, pHoly = pcall(Game.GetHolyCityForReligion, playerReligionId, activePlayerID)
                if okH and pHoly ~= nil then
                    holyCityDto = {
                        __is_object = true,
                        city_id = pHoly:GetID(),
                        name = safeLocale(pHoly:GetName()),
                        x = pHoly:GetX(),
                        y = pHoly:GetY(),
                    }
                end
            end
        end
    elseif okHasPan and hasCreatedPantheon == true and pantheonBeliefDto ~= nil then
        table.insert(playerBeliefs, pantheonBeliefDto)
    end

    -- 3. 自动信仰购买当前偏好与合法可选池
    local curFaithPrefTypeId = safeNumberMethod(pPlayer, "GetFaithPurchaseType", 0)
    local curFaithPrefItemId = safeNumberMethod(pPlayer, "GetFaithPurchaseIndex", 0)
    local curFaithPrefTypeName = resolveFaithPurchaseTypeName(curFaithPrefTypeId)
    local curFaithPrefItemType = nil
    if curFaithPrefTypeName == "FAITH_PURCHASE_UNIT" then
        curFaithPrefItemType = resolveRowType(GameInfo and GameInfo.Units, curFaithPrefItemId)
    elseif curFaithPrefTypeName == "FAITH_PURCHASE_BUILDING" then
        curFaithPrefItemType = resolveRowType(GameInfo and GameInfo.Buildings, curFaithPrefItemId)
    end

    local faithPurchasePref = {
        __is_object = true,
        type_id = curFaithPrefTypeId,
        type_name = curFaithPrefTypeName,
        item_id = curFaithPrefItemId,
        item_type = curFaithPrefItemType,
    }
    local availableFaithPurchaseOptions = (not religionDisabled)
        and collectAvailableFaithPurchaseOptions(pPlayer) or {}

    -- 4. 全球已创立宗教列表（迷雾红线：未遇文明匿名化）与可用宗教图标差集
    local worldReligions = {}
    local foundedReligionSet = {}
    local religionScanIds = {}
    local religionScanSeen = {}

    local pantheonEnumId = (ReligionTypes and ReligionTypes.RELIGION_PANTHEON) or 0
    if isInteger(pantheonEnumId) and pantheonEnumId >= 0 then
        table.insert(religionScanIds, pantheonEnumId)
        religionScanSeen[pantheonEnumId] = true
    end

    local maxCivPlayers = (GameDefines and type(GameDefines.MAX_CIV_PLAYERS) == "number")
        and GameDefines.MAX_CIV_PLAYERS or getMaxPlayers()
    if Players ~= nil then
        for pid = 0, maxCivPlayers - 1 do
            local pOther = Players[pid]
            if pOther ~= nil then
                local okEver, everAlive = safeCallMethod(pOther, "IsEverAlive")
                local okAlive, isAlive = safeCallMethod(pOther, "IsAlive")
                if (okEver and everAlive == true) or (not okEver and okAlive and isAlive == true) then
                    local okOtherRel, hasOtherRel = safeCallMethod(pOther, "HasCreatedReligion")
                    if okOtherRel and hasOtherRel == true then
                        local relId = safeNumberMethod(pOther, "GetReligionCreatedByPlayer", -1)
                        if relId >= 0 then
                            foundedReligionSet[relId] = true
                            if not religionScanSeen[relId] then
                                table.insert(religionScanIds, relId)
                                religionScanSeen[relId] = true
                            end

                            local otherTeam = pOther:GetTeam()
                            local hasMet = (pid == activePlayerID)
                                or (pActiveTeam ~= nil and pActiveTeam.IsHasMet ~= nil
                                    and otherTeam ~= nil and pActiveTeam:IsHasMet(otherTeam) == true)

                            local founderId = hasMet and pid or -1
                            local founderName = "Unknown"
                            if hasMet then
                                local okCiv, civDesc = safeCallMethod(pOther, "GetCivilizationShortDescription")
                                if okCiv and type(civDesc) == "string" and civDesc ~= "" then
                                    founderName = safeLocale(civDesc)
                                else
                                    founderName = "Player " .. tostring(pid)
                                end
                            end

                            local holyName = "Unknown"
                            local holyX, holyY = nil, nil
                            if hasMet and Game ~= nil and type(Game.GetHolyCityForReligion) == "function" then
                                local okH, pHoly = pcall(Game.GetHolyCityForReligion, relId, pid)
                                if okH and pHoly ~= nil then
                                    holyName = safeLocale(pHoly:GetName())
                                    local hPlot = pHoly:Plot()
                                    if hPlot ~= nil and hPlot:IsRevealed(activeTeam) == true then
                                        holyX = pHoly:GetX()
                                        holyY = pHoly:GetY()
                                    end
                                end
                            end

                            local relBeliefs = {}
                            if Game ~= nil and type(Game.GetBeliefsInReligion) == "function" then
                                local okB, bList = pcall(Game.GetBeliefsInReligion, relId)
                                if okB and type(bList) == "table" then
                                    for _, bId in ipairs(bList) do
                                        local bDto = serializeBeliefRow(bId)
                                        if bDto ~= nil then
                                            table.insert(relBeliefs, bDto)
                                        end
                                    end
                                end
                            end

                            local numCitiesFollowing = (Game ~= nil and type(Game.GetNumCitiesFollowing) == "function")
                                and (select(2, pcall(Game.GetNumCitiesFollowing, relId)) or 0) or 0

                            table.insert(worldReligions, {
                                __is_object = true,
                                religion_id = relId,
                                religion_type = resolveReligionTypeStr(relId),
                                name = resolveReligionName(relId),
                                founder_id = founderId,
                                founder_name = founderName,
                                holy_city_name = holyName,
                                holy_city_x = holyX,
                                holy_city_y = holyY,
                                num_cities_following = numCitiesFollowing,
                                beliefs = relBeliefs,
                            })
                        end
                    end
                end
            end
        end
    end

    -- 严格遵循 WP-0 实机定论：遍历 GameInfo.Religions() 跳过 RELIGION_PANTHEON 并按已创立差集过滤
    local availableReligions = {}
    if (not religionDisabled) and GameInfo ~= nil and GameInfo.Religions ~= nil then
        for relRow in GameInfo.Religions() do
            if relRow ~= nil and isInteger(relRow.ID) and type(relRow.Type) == "string"
                and relRow.Type ~= "" and relRow.Type ~= "RELIGION_PANTHEON"
            then
                local alreadyFounded = (foundedReligionSet[relRow.ID] == true)
                if (not alreadyFounded) and Game ~= nil and type(Game.HasBeenFounded) == "function" then
                    local okF, isF = pcall(Game.HasBeenFounded, relRow.ID)
                    if okF and isF == true then
                        alreadyFounded = true
                    end
                end
                if not alreadyFounded then
                    table.insert(availableReligions, {
                        __is_object = true,
                        religion_id = relRow.ID,
                        religion_type = relRow.Type,
                        name = safeLocale(relRow.Description or relRow.Type),
                    })
                end
            end
        end
    end

    -- 5. 己方全部城市与当前视野可见（IsVisible）他国城市的信徒/宗教压力分布
    local cityReligions = {}
    if Players ~= nil then
        local maxP = getMaxPlayers()
        for pid = 0, maxP - 1 do
            local pOwner = Players[pid]
            if pOwner ~= nil and pOwner:IsAlive() == true and pOwner.Cities ~= nil then
                local isOwn = (pid == activePlayerID)
                for pCity in pOwner:Cities() do
                    if pCity ~= nil then
                        local includeCity = isOwn
                        if not includeCity then
                            local cPlot = pCity:Plot()
                            if cPlot ~= nil and cPlot:IsVisible(activeTeam) == true then
                                includeCity = true
                            end
                        end
                        if includeCity then
                            table.insert(cityReligions, collectCityReligionEntry(pCity, religionScanIds))
                        end
                    end
                end
            end
        end
    end

    -- 6. 5 类待选信条池与当前宗教类阻塞名
    local rawBlockingId = safeNumberMethod(pPlayer, "GetEndTurnBlockingType", -1)
    local blockingName = resolveBlockingTypeName(rawBlockingId)
    local currentReligionBlocking = RELIGION_BLOCKING_SET[blockingName] and blockingName or nil

    local pendingBeliefPools = {
        __is_object = true,
        pantheon_beliefs = (not religionDisabled) and collectBeliefPool("GetAvailablePantheonBeliefs") or {},
        founder_beliefs = (not religionDisabled) and collectBeliefPool("GetAvailableFounderBeliefs") or {},
        follower_beliefs = (not religionDisabled) and collectBeliefPool("GetAvailableFollowerBeliefs") or {},
        enhancer_beliefs = (not religionDisabled) and collectBeliefPool("GetAvailableEnhancerBeliefs") or {},
        reformation_beliefs = (not religionDisabled) and collectBeliefPool("GetAvailableReformationBeliefs") or {},
    }

    return {
        __is_object = true,
        religion_disabled = religionDisabled,
        faith = faith,
        faith_per_turn = faithPerTurn,
        faith_from_cities = faithFromCities,
        faith_from_minor_civs = faithFromMinors,
        faith_from_religion = faithFromReligion,
        min_faith_next_pantheon = minFaithPantheon,
        min_faith_next_prophet = minFaithProphet,
        religions_still_to_found = religionsStillToFound,
        can_create_pantheon_now = (okPanNow and canCreatePantheonNow == true),
        can_create_pantheon_ever = (okPanEver and canCreatePantheonEver == true),
        has_created_pantheon = (okHasPan and hasCreatedPantheon == true),
        pantheon_belief = pantheonBeliefDto,
        has_created_religion = (okHasRel and hasCreatedReligion == true),
        player_religion_id = (playerReligionId >= 0) and playerReligionId or nil,
        player_religion_type = playerReligionType,
        player_religion_name = playerReligionName,
        has_enhanced_religion = hasEnhancedReligion,
        is_byzantine_bonus_belief = (okByz and isByzantineBonus == true),
        holy_city = holyCityDto,
        player_beliefs = playerBeliefs,
        faith_purchase_preference = faithPurchasePref,
        available_faith_purchase_options = availableFaithPurchaseOptions,
        world_religions = worldReligions,
        available_religions = availableReligions,
        city_religions = cityReligions,
        pending_belief_pools = pendingBeliefPools,
        current_religion_blocking = currentReligionBlocking,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectGreatPersonCandidates(pPlayer, sourceKind)
-- 做什么：参照官方 ChooseFreeItem.lua / ChooseFaithGreatPerson.lua / ChooseMayaBonus.lua
--         枚举指定来源的伟人候选项与资格判定原因。
-- 为什么：三类伟人阻塞（自由/信仰/玛雅）的过滤规则各不相同，集中封装避免查询与执行漂移。
-- 输入：pPlayer（存活玩家对象）、sourceKind（"FREE" | "FAITH" | "MAYA"）。
-- 输出：GreatPersonCandidateDTO 数组。
-- -----------------------------------------------------------------------------
local function collectGreatPersonCandidates(pPlayer, sourceKind)
    local out = {}
    if GameInfo == nil or GameInfo.Units == nil then
        return out
    end

    local okPan, hasPantheon = safeCallMethod(pPlayer, "HasCreatedPantheon")
    local okRel, hasReligion = safeCallMethod(pPlayer, "HasCreatedReligion")
    local stillToFound = (Game ~= nil and type(Game.GetNumReligionsStillToFound) == "function")
        and (select(2, pcall(Game.GetNumReligionsStillToFound)) or 0) or 0
    local okMayaFree, isFreeMaya = safeCallMethod(pPlayer, "IsFreeMayaGreatPersonChoice")

    for unit in GameInfo.Units() do
        if unit ~= nil and isInteger(unit.ID) and type(unit.Type) == "string" and unit.Type ~= ""
            and unit.Special == "SPECIALUNIT_PEOPLE"
        then
            local okTrain, canTrain = safeCallMethod(pPlayer, "CanTrain", unit.ID, true, true, true, false)
            if okTrain and canTrain == true then
                local eligible = true
                local disabledReason = nil

                if sourceKind == "FREE" then
                    if unit.FoundReligion == true and not (okPan and hasPantheon == true) then
                        eligible = false
                        disabledReason = "Requires pantheon to choose Great Prophet"
                    end
                elseif sourceKind == "FAITH" then
                    if unit.Type == "UNIT_PROPHET" then
                        if not (okPan and hasPantheon == true)
                            or ((not (okRel and hasReligion == true)) and stillToFound <= 0)
                        then
                            eligible = false
                            disabledReason = "Prophet unavailable from faith (no pantheon or no religions left)"
                        end
                    else
                        local reqBranchType = FAITH_GP_POLICY_REQUIREMENTS[unit.Type]
                        if reqBranchType ~= nil and GameInfo.PolicyBranchTypes ~= nil then
                            local bRow = GameInfo.PolicyBranchTypes[reqBranchType]
                            if bRow ~= nil and isInteger(bRow.ID) then
                                local okFin, isFin = safeCallMethod(pPlayer, "IsPolicyBranchFinished", bRow.ID)
                                if not (okFin and isFin == true) then
                                    eligible = false
                                    disabledReason = "Requires finished policy branch: " .. reqBranchType
                                end
                            end
                        end
                    end
                elseif sourceKind == "MAYA" then
                    local earlierBaktun = safeNumberMethod(pPlayer, "GetUnitBaktun", 0, unit.ID)
                    if earlierBaktun > 0 and not (okMayaFree and isFreeMaya == true) then
                        eligible = false
                        disabledReason = "Already chosen in earlier Maya Baktun " .. tostring(earlierBaktun)
                    end
                end

                table.insert(out, {
                    __is_object = true,
                    unit_id = unit.ID,
                    unit_type = unit.Type,
                    name = safeLocale(unit.Description or unit.Type),
                    eligible = eligible,
                    disabled_reason = disabledReason,
                })
            end
        end
    end

    return out
end

-- -----------------------------------------------------------------------------
-- 函数：resolvePublicOpinionName(opinionId) / resolveArtifactTypeName(artifactTypeId) /
--       findArchaeologistOnPlot(pPlot, activePlayerID)
-- 做什么：枚举公共舆论与考古文物类别名称，并在指定地块定位己方考古学家单位 ID。
-- 为什么：即使 BUTTONPOPUP_CHOOSE_ARCHAEOLOGY 未捕获或已过帧，仍可稳定定位考古学家。
-- 输入：对应枚举 ID 或地块对象。
-- 输出：名称字符串或单位 ID（nil）。
-- -----------------------------------------------------------------------------
local function resolvePublicOpinionName(opinionId)
    if PublicOpinionTypes ~= nil then
        if opinionId == PublicOpinionTypes.PUBLIC_OPINION_CONTENT then
            return "CONTENT"
        elseif opinionId == PublicOpinionTypes.PUBLIC_OPINION_DISSIDENTS then
            return "DISSIDENTS"
        elseif opinionId == PublicOpinionTypes.PUBLIC_OPINION_CIVIL_RESISTANCE then
            return "CIVIL_RESISTANCE"
        elseif opinionId == PublicOpinionTypes.PUBLIC_OPINION_REVOLUTIONARY_WAVE then
            return "REVOLUTIONARY_WAVE"
        end
    end
    return "CONTENT"
end

local function resolveArtifactTypeName(artifactTypeId)
    if not isInteger(artifactTypeId) or artifactTypeId < 0 then
        return nil
    end
    return resolveRowType(GameInfo and GameInfo.GreatWorkArtifactClasses, artifactTypeId)
end

local function findArchaeologistOnPlot(pPlot, activePlayerID)
    if pPlot == nil or pPlot.GetNumUnits == nil or pPlot.GetUnit == nil then
        return nil
    end
    local numUnits = pPlot:GetNumUnits() or 0
    for i = 0, numUnits - 1 do
        local pUnit = pPlot:GetUnit(i)
        if isUnitAlive(pUnit) and pUnit:GetOwner() == activePlayerID then
            if resolveUnitTypeStr(pUnit:GetUnitType()) == "UNIT_ARCHAEOLOGIST" then
                return pUnit:GetID()
            end
        end
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetIdeologyAndSpecialChoices(activePlayerID, popupMeta)  [WP-C]
-- 做什么：统一采集首次选择意识形态、民众不满革命切意识形态、自由/信仰/玛雅长计历伟人选择
--         以及考古发掘抉择（地标 vs 文物 vs 文化复兴）的全部只读态势与合法候选项。
-- 为什么：
--   1. 严格复刻官方 ChooseIdeologyPopup.lua / SocialPolicyPopup.lua / ChooseFreeItem.lua /
--      ChooseFaithGreatPerson.lua / ChooseMayaBonus.lua / ChooseArchaeologyPopup.lua；
--   2. 严守战争迷雾红线（意识形态采纳列表仅暴露已遇文明 player_id）与零状态原则
--      （弹窗瞬态通过 popupMeta 只读入参传入）；
--   3. 零 UI 选区副作用，可安全纳入 AI 回合只读白名单。
-- 输入：activePlayerID（当前玩家 ID）、popupMeta（可选表，含 archaeology_unit_index 等）。
-- 输出：IdeologyAndSpecialChoicesDTO 表（带 __is_object = true）。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetIdeologyAndSpecialChoices(activePlayerID, popupMeta)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local rawBlockingId = safeNumberMethod(pPlayer, "GetEndTurnBlockingType", -1)
    local blockingTypeName = resolveBlockingTypeName(rawBlockingId)

    -- 1. 意识形态首次选择与革命切换态势
    local currentIdeologyId = safeNumberMethod(pPlayer, "GetLateGamePolicyTree", -1)
    local currentIdeologyType = nil
    local currentIdeologyName = nil
    if currentIdeologyId >= 0 and GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil then
        local row = GameInfo.PolicyBranchTypes[currentIdeologyId]
        if row ~= nil then
            currentIdeologyType = row.Type
            currentIdeologyName = safeLocale(row.Description or row.Type)
        end
    end

    -- 汇总全球存活文明的意识形态采纳计数与已遇文明清单（严守迷雾）
    local adoptedTotalByBranch = {}
    local adoptedMetByBranch = {}
    local maxCivPlayers = (GameDefines and type(GameDefines.MAX_CIV_PLAYERS) == "number")
        and GameDefines.MAX_CIV_PLAYERS or getMaxPlayers()
    if Players ~= nil then
        for pid = 0, maxCivPlayers - 1 do
            local pOther = Players[pid]
            if pOther ~= nil and pOther:IsAlive() == true then
                local bId = safeNumberMethod(pOther, "GetLateGamePolicyTree", -1)
                if bId >= 0 then
                    adoptedTotalByBranch[bId] = (adoptedTotalByBranch[bId] or 0) + 1
                    adoptedMetByBranch[bId] = adoptedMetByBranch[bId] or {}
                    local otherTeam = pOther:GetTeam()
                    local hasMet = (pid == activePlayerID)
                        or (pActiveTeam ~= nil and pActiveTeam.IsHasMet ~= nil
                            and otherTeam ~= nil and pActiveTeam:IsHasMet(otherTeam) == true)
                    if hasMet then
                        table.insert(adoptedMetByBranch[bId], pid)
                    end
                end
            end
        end
    end

    local availableIdeologies = {}
    if GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil then
        for branch in GameInfo.PolicyBranchTypes() do
            if branch ~= nil and isInteger(branch.ID) and type(branch.Type) == "string"
                and branch.Type ~= "" and branch.PurchaseByLevel == true
            then
                local freeBonus = 0
                if Game ~= nil and type(Game.GetNumFreePolicies) == "function" then
                    local okF, fVal = pcall(Game.GetNumFreePolicies, branch.ID)
                    if okF and type(fVal) == "number" then
                        freeBonus = fVal
                    end
                end
                table.insert(availableIdeologies, {
                    __is_object = true,
                    branch_id = branch.ID,
                    branch_type = branch.Type,
                    name = safeLocale(branch.Description or branch.Type),
                    free_tenets_bonus = freeBonus,
                    adopted_count = adoptedTotalByBranch[branch.ID] or 0,
                    adopted_by_met_players = adoptedMetByBranch[branch.ID] or {},
                })
            end
        end
    end

    local opinionTypeId = safeNumberMethod(pPlayer, "GetPublicOpinionType", 0)
    local opinionUnhappiness = safeNumberMethod(pPlayer, "GetPublicOpinionUnhappiness", 0)
    local preferredIdeologyId = safeNumberMethod(pPlayer, "GetPublicOpinionPreferredIdeology", -1)
    local preferredIdeologyType = nil
    local preferredIdeologyName = nil
    if preferredIdeologyId >= 0 and GameInfo ~= nil and GameInfo.PolicyBranchTypes ~= nil then
        local prefRow = GameInfo.PolicyBranchTypes[preferredIdeologyId]
        if prefRow ~= nil then
            preferredIdeologyType = prefRow.Type
            preferredIdeologyName = safeLocale(prefRow.Description or prefRow.Type)
        end
    end

    local canRevolution = (currentIdeologyId >= 0)
        and (opinionUnhappiness > 0)
        and (preferredIdeologyId >= 0)
        and (preferredIdeologyId ~= currentIdeologyId)

    local anarchyTurns = (GameDefines and type(GameDefines.SWITCH_POLICY_BRANCHES_ANARCHY_TURNS) == "number")
        and GameDefines.SWITCH_POLICY_BRANCHES_ANARCHY_TURNS or 2
    local tenetsLost = (GameDefines and type(GameDefines.SWITCH_POLICY_BRANCHES_TENETS_LOST) == "number")
        and GameDefines.SWITCH_POLICY_BRANCHES_TENETS_LOST or 2
    local currentTenetsCount = (currentIdeologyId >= 0)
        and safeNumberMethod(pPlayer, "GetNumPoliciesInBranch", 0, currentIdeologyId) or 0

    local ideologyDto = {
        __is_object = true,
        current_ideology_id = (currentIdeologyId >= 0) and currentIdeologyId or nil,
        current_ideology_type = currentIdeologyType,
        current_ideology_name = currentIdeologyName,
        can_choose_ideology_now = (blockingTypeName == "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY" and currentIdeologyId < 0),
        available_ideologies = availableIdeologies,
        revolution = {
            __is_object = true,
            can_revolution = canRevolution,
            public_opinion_type = resolvePublicOpinionName(opinionTypeId),
            public_opinion_unhappiness = opinionUnhappiness,
            preferred_ideology_id = (preferredIdeologyId >= 0) and preferredIdeologyId or nil,
            preferred_ideology_type = preferredIdeologyType,
            preferred_ideology_name = preferredIdeologyName,
            anarchy_turns = anarchyTurns,
            current_tenets_count = currentTenetsCount,
            tenets_lost = tenetsLost,
        },
    }

    -- 2. 自由伟人 / 信仰伟人 / 玛雅长计历伟人选择
    local freeGpCount = safeNumberMethod(pPlayer, "GetNumFreeGreatPeople", 0)
    local faithGpCount = safeNumberMethod(pPlayer, "GetNumFaithGreatPeople", 0)
    local mayaBoostsCount = safeNumberMethod(pPlayer, "GetNumMayaBoosts", 0)
    local okMayaFree, isFreeMaya = safeCallMethod(pPlayer, "IsFreeMayaGreatPersonChoice")

    local greatPersonChoicesDto = {
        __is_object = true,
        pending_free_count = freeGpCount,
        available_free_units = (freeGpCount > 0) and collectGreatPersonCandidates(pPlayer, "FREE") or {},
        pending_faith_count = faithGpCount,
        available_faith_units = (faithGpCount > 0) and collectGreatPersonCandidates(pPlayer, "FAITH") or {},
        pending_maya_count = mayaBoostsCount,
        is_free_maya_choice = (okMayaFree and isFreeMaya == true),
        available_maya_units = (mayaBoostsCount > 0) and collectGreatPersonCandidates(pPlayer, "MAYA") or {},
    }

    -- 3. 考古发掘抉择（对齐 ChooseArchaeologyPopup.lua:96-305）
    local okDig, pDigPlot = safeCallMethod(pPlayer, "GetNextDigCompletePlot")
    if not okDig then
        pDigPlot = nil
    end

    local archaeologyDto = {
        __is_object = true,
        has_pending_dig = (pDigPlot ~= nil),
        available_choices = {},
    }

    if pDigPlot ~= nil then
        local okWritten, isWritten = safeCallMethod(pDigPlot, "HasWrittenArtifact")
        local writtenFlag = (okWritten and isWritten == true)
        local artifactTypeId = safeNumberMethod(pDigPlot, "GetArchaeologyArtifactType", -1)
        local artifactTypeName = resolveArtifactTypeName(artifactTypeId)
        local player1Id = safeNumberMethod(pDigPlot, "GetArchaeologyArtifactPlayer1", -1)
        local player2Id = safeNumberMethod(pDigPlot, "GetArchaeologyArtifactPlayer2", -1)
        local eraId = safeNumberMethod(pDigPlot, "GetArchaeologyArtifactEra", -1)
        local workId = writtenFlag and safeNumberMethod(pDigPlot, "GetArchaeologyArtifactWork", -1) or -1
        local writtenCulture = writtenFlag and safeNumberMethod(pPlayer, "GetWrittenArtifactCulture", 0) or 0

        local artifactName = ""
        if Game ~= nil and type(Game.GetArtifactName) == "function" then
            local okAN, aName = pcall(Game.GetArtifactName, pDigPlot)
            if okAN and type(aName) == "string" then
                artifactName = safeLocale(aName)
            end
        end

        local artSlotId = (GameInfo ~= nil and GameInfo.GreatWorkSlots ~= nil
            and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_ART_ARTIFACT"] ~= nil)
            and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_ART_ARTIFACT"].ID or nil
        local writingSlotId = (GameInfo ~= nil and GameInfo.GreatWorkSlots ~= nil
            and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_LITERATURE"] ~= nil)
            and GameInfo.GreatWorkSlots["GREAT_WORK_SLOT_LITERATURE"].ID or nil

        local okArtSlot, hasArtSlot = false, false
        if artSlotId ~= nil then
            okArtSlot, hasArtSlot = safeCallMethod(pPlayer, "HasAvailableGreatWorkSlot", artSlotId)
        end
        local okWrtSlot, hasWritingSlot = false, false
        if writingSlotId ~= nil then
            okWrtSlot, hasWritingSlot = safeCallMethod(pPlayer, "HasAvailableGreatWorkSlot", writingSlotId)
        end

        local show2ndPlayer = (artifactTypeName ~= "ARTIFACT_BARBARIAN_CAMP")
            and (artifactTypeName ~= "ARTIFACT_ANCIENT_RUIN")
            and (player2Id >= 0)

        local choices = {}
        if not writtenFlag then
            if okArtSlot and hasArtSlot == true then
                table.insert(choices, {
                    __is_object = true,
                    choice_id = 2,
                    choice_name = "ARTIFACT_PLAYER1",
                    target_player_id = (player1Id >= 0) and player1Id or nil,
                })
                if show2ndPlayer then
                    table.insert(choices, {
                        __is_object = true,
                        choice_id = 3,
                        choice_name = "ARTIFACT_PLAYER2",
                        target_player_id = player2Id,
                    })
                end
            end
            table.insert(choices, {
                __is_object = true,
                choice_id = 1,
                choice_name = "LANDMARK",
                target_player_id = nil,
            })
        else
            if okWrtSlot and hasWritingSlot == true then
                table.insert(choices, {
                    __is_object = true,
                    choice_id = 5,
                    choice_name = "WRITTEN_ARTIFACT",
                    target_player_id = (player1Id >= 0) and player1Id or nil,
                })
            end
            table.insert(choices, {
                __is_object = true,
                choice_id = 4,
                choice_name = "CULTURAL_RENAISSANCE",
                target_player_id = nil,
            })
        end

        local popupUnitId = (type(popupMeta) == "table" and isInteger(popupMeta.archaeology_unit_index))
            and popupMeta.archaeology_unit_index or nil
        local unitId = popupUnitId or findArchaeologistOnPlot(pDigPlot, activePlayerID)

        archaeologyDto.plot_x = pDigPlot:GetX()
        archaeologyDto.plot_y = pDigPlot:GetY()
        archaeologyDto.unit_id = unitId
        archaeologyDto.is_written_artifact = writtenFlag
        archaeologyDto.artifact_type_id = (artifactTypeId >= 0) and artifactTypeId or nil
        archaeologyDto.artifact_type_name = artifactTypeName
        archaeologyDto.artifact_name = artifactName
        archaeologyDto.artifact_era = resolveRowType(GameInfo and GameInfo.Eras, eraId)
        archaeologyDto.player1_id = (player1Id >= 0) and player1Id or nil
        archaeologyDto.player2_id = (player2Id >= 0) and player2Id or nil
        archaeologyDto.work_id = (workId >= 0) and workId or nil
        archaeologyDto.written_culture_bonus = writtenCulture
        archaeologyDto.has_art_slot = (okArtSlot and hasArtSlot == true)
        archaeologyDto.has_writing_slot = (okWrtSlot and hasWritingSlot == true)
        archaeologyDto.available_choices = choices
    end

    return {
        __is_object = true,
        blocking_type_name = blockingTypeName,
        ideology = ideologyDto,
        great_person_choices = greatPersonChoicesDto,
        archaeology = archaeologyDto,
    }
end
