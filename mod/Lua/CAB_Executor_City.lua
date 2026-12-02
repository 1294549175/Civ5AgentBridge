-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_City.lua
-- 职责：CAB_TaskExecutor 城市治理与城防执行域（横向拆分域 3/6）。
--       承载城防炮击（StartCityRangeAttack）、买建筑/单位（PurchaseCityItem）、
--       设产（SetCityProduction）与买地（PurchaseCityPlot），并向核心注册
--       CITY_ATTACK / BUY_PLOT / PURCHASE_ITEM / SET_PRODUCTION 四类异步结算处理器；
--       后续 WP-B 在此扩展攻城占领弹窗处置、市民/专家微操与队列/卖建筑。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_City.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local debugLog = Core.debugLog
local isInteger = Core.isInteger
local isUnitAlive = Core.isUnitAlive
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local checkHostileOrWarPrecondition = Core.checkHostileOrWarPrecondition
local commitDeclareWarIfNeeded = Core.commitDeclareWarIfNeeded
local getCityAttackRange = Core.getCityAttackRange
local captureDualCenterRevealedSet = Core.captureDualCenterRevealedSet
local captureTargetCitySnapshot = Core.captureTargetCitySnapshot
local safeCallBool = Core.safeCallBool
local resolvePlotFromCoords = Core.resolvePlotFromCoords
local collectDeltaObservation = Core.collectDeltaObservation
local attachWarDeclaredFields = Core.attachWarDeclaredFields
local resolveGameInfoEntry = Core.resolveGameInfoEntry


-- -----------------------------------------------------------------------------
-- 函数：resolveBuyPlotCoords(baselineContext)
-- 做什么：提取 BUY_PLOT 基线中的目标地块坐标，兼容 targetX/targetY 与 plotX/plotY。
-- 为什么：保持与 UNIT_ACTION / CITY_ATTACK 一致的字段规范，同时兼容 WP4 扩展调用。
-- 输入：baselineContext（表）。
-- 输出：(tx, ty)。
-- -----------------------------------------------------------------------------
local function resolveBuyPlotCoords(baselineContext)
    local tx = baselineContext.targetX
    if tx == nil then
        tx = baselineContext.plotX
    end
    local ty = baselineContext.targetY
    if ty == nil then
        ty = baselineContext.plotY
    end
    return tx, ty
end

-- -----------------------------------------------------------------------------
-- 函数：countNewlyRevealedTiles(activePlayerID, centerX, centerY, scanRadius, revealedBefore)

-- -----------------------------------------------------------------------------
local function snapshotAliveUnitIds(pPlayer)
    local ids = {}
    if pPlayer ~= nil and pPlayer.Units ~= nil then
        for pUnit in pPlayer:Units() do
            if isUnitAlive(pUnit) then
                ids[pUnit:GetID()] = true
            end
        end
    end
    return ids
end

local function findNewlySpawnedUnitId(pPlayer, beforeIds, cityX, cityY, expectedUnitTypeId)
    if pPlayer == nil or pPlayer.Units == nil or type(beforeIds) ~= "table" then
        return nil
    end
    local exactMatchId = nil
    local cityTileMatchId = nil
    local typeMatchId = nil
    local anyNewId = nil

    for pUnit in pPlayer:Units() do
        if isUnitAlive(pUnit) then
            local uid = pUnit:GetID()
            if not beforeIds[uid] then
                local onCity = (pUnit:GetX() == cityX and pUnit:GetY() == cityY)
                local sameType = (pUnit:GetUnitType() == expectedUnitTypeId)
                if onCity and sameType then
                    exactMatchId = uid
                elseif onCity then
                    cityTileMatchId = uid
                elseif sameType then
                    typeMatchId = uid
                elseif anyNewId == nil then
                    anyNewId = uid
                end
            end
        end
    end
    return exactMatchId or cityTileMatchId or typeMatchId or anyNewId
end

-- SetCityProduction 各类订单对应的原生 BNW 当前生产项查询方法
local PRODUCTION_GETTER_BY_CATEGORY = {
    BUILDING = "GetProductionBuilding",
    UNIT = "GetProductionUnit",
    PROJECT = "GetProductionProject",
    PROCESS = "GetProductionProcess",
}

-- -----------------------------------------------------------------------------
-- 函数：isCityPurchaseApplied(pPlayer, pCity, baselineContext)
-- 做什么：判定 PURCHASE_ITEM 购买指令是否已在真实引擎中完成落地。
-- 为什么：BNW 实机验证 Game.CityPurchaseBuilding / CityPurchaseUnit 经消息队列跨帧生效，
--         建筑按 GetNumRealBuilding 增量判定，单位按 findNewlySpawnedUnitId 差分判定。
-- 输入：pPlayer、pCity、baselineContext。
-- 输出：(applied: boolean, spawnedUnitId: int | nil)。
-- -----------------------------------------------------------------------------
local function isCityPurchaseApplied(pPlayer, pCity, baselineContext)
    if pCity == nil or type(baselineContext) ~= "table" then
        return false, nil
    end
    if baselineContext.itemCategory == "UNIT" then
        local spawnedId = findNewlySpawnedUnitId(
            pPlayer,
            baselineContext.beforeUnitIds,
            baselineContext.cityX,
            baselineContext.cityY,
            baselineContext.itemId
        )
        return (spawnedId ~= nil), spawnedId
    end
    local beforeCount = (type(baselineContext.beforeBuildingCount) == "number")
        and baselineContext.beforeBuildingCount or 0
    local nowCount = (pCity.GetNumRealBuilding ~= nil and isInteger(baselineContext.itemId))
        and (pCity:GetNumRealBuilding(baselineContext.itemId) or 0) or 0
    return (nowCount > beforeCount), nil
end

-- -----------------------------------------------------------------------------
-- 函数：isCityProductionApplied(pCity, baselineContext)
-- 做什么：判定 SET_PRODUCTION 设产/追加指令是否已在真实引擎队列中生效。
-- 为什么：BNW 实机验证 Game.CityPushOrder 经消息队列跨帧生效；追加队列时核验队列长度
--         递增，清空/首项设产时优先核验原生 GetProductionBuilding/Unit/Project/Process ID。
-- 输入：pCity、baselineContext。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isCityProductionApplied(pCity, baselineContext)
    if pCity == nil or type(baselineContext) ~= "table" then
        return false
    end
    local queueLenNow = (pCity.GetOrderQueueLength ~= nil and pCity:GetOrderQueueLength()) or 0
    local queueLenBefore = (type(baselineContext.queueLenBefore) == "number")
        and baselineContext.queueLenBefore or 0
    local shouldClear = (baselineContext.clearQueue ~= false)

    if (not shouldClear) and queueLenBefore > 0 then
        return queueLenNow > queueLenBefore
    end

    local getterName = PRODUCTION_GETTER_BY_CATEGORY[baselineContext.orderCategory]
    if getterName ~= nil and pCity[getterName] ~= nil and isInteger(baselineContext.itemId) then
        local okGet, activeId = pcall(function() return pCity[getterName](pCity) end)
        if okGet and activeId == baselineContext.itemId then
            return true
        end
        return false
    end

    local summaryNow = CAB_Collector.SerializeCitySummary(pCity)
    local prodNow = (summaryNow ~= nil and summaryNow.current_production) or "NONE"
    return (queueLenNow >= 1) and (prodNow ~= "NONE")
end


-- SetCityProduction 4 类订单映射（对齐官方 ProductionPopup.lua 与 BNW OrderTypes）
local ORDER_CATEGORY_SPECS = {
    BUILDING = {
        infoTableName = "Buildings",
        orderKey = "ORDER_CONSTRUCT",
        checkMethod = "CanConstruct",
    },
    UNIT = {
        infoTableName = "Units",
        orderKey = "ORDER_TRAIN",
        checkMethod = "CanTrain",
    },
    PROJECT = {
        infoTableName = "Projects",
        orderKey = "ORDER_CREATE",
        checkMethod = "CanCreate",
    },
    PROCESS = {
        infoTableName = "Processes",
        orderKey = "ORDER_MAINTAIN",
        checkMethod = "CanMaintain",
    },
}


-- -----------------------------------------------------------------------------
-- 函数：notifySpecificCityInfoDirty(activePlayerID, cityID, updateType)
-- 做什么：通过 pcall 安全触发 Events.SpecificCityInfoDirty 刷新城市横幅/生产/购买 UI。
-- 为什么：对齐官方 ProductionPopup.lua 与 WorldView.lua，且防止测试或异常宿主缺少事件槽位。
-- 输入：activePlayerID、cityID、updateType（CityUpdateTypes 枚举值）。
-- 输出：nil。
-- -----------------------------------------------------------------------------
local function notifySpecificCityInfoDirty(activePlayerID, cityID, updateType)
    if Events ~= nil and Events.SpecificCityInfoDirty ~= nil then
        pcall(Events.SpecificCityInfoDirty, activePlayerID, cityID, updateType)
    end
end

-- -----------------------------------------------------------------------------
-- 函数：checkCityDomesticWritable(pCity)
-- 做什么：校验城市当前不处于傀儡、占领抵抗或焚城受限状态。
-- 为什么：SetCityProduction 与 PurchaseCityPlot 均严禁对受限城发包（对齐官方
--         ProductionPopup.lua 与 CityView.lua），确保校验失败零写入副作用（E-02）。
-- 输入：pCity（己方 City 对象）。
-- 输出：(ok: boolean, errMsg: string | nil)。
-- -----------------------------------------------------------------------------
local function checkCityDomesticWritable(pCity)
    if safeCallBool(pCity, "IsPuppet") then
        return false, "Puppet city does not allow this domestic action"
    end
    if safeCallBool(pCity, "IsResistance") then
        return false, "City in resistance does not allow this domestic action"
    end
    if safeCallBool(pCity, "IsRazing") then
        return false, "Razing city does not allow this domestic action"
    end
    return true, nil
end

-- -----------------------------------------------------------------------------

-- 函数：CAB_Executor.StartCityRangeAttack(activePlayerID, cityID, targetX, targetY, allowDeclareWar)
-- 做什么：校验己方城市远程反击合法性并驱动城防炮击射程内实时可见敌军，返回异步结算基线。
-- 为什么：
--   1. 严格落实 E-01（活动回合与消息队列门控）、E-02（失败零写入、不改变选区）；
--   2. 严格落实 E-03（目标格必须实时可见且经 InspectPlotUnits 过滤隐形敌军，严禁对迷雾/黑雾
--      调用 CanRangeStrikeAt）与 E-04 / D-03（默认防误宣战，allowDeclareWar=true 可控宣战）；
--   3. 严格参照本机官方 WorldView.lua:519 调用序列（ClearSelectionList -> SelectCity ->
--      SelectedCitiesGameNetMessage -> SpecificCityInfoDirty -> ClearSelectedCities）。
-- 输入：
--   activePlayerID (int)       - 当前人类玩家 ID
--   cityID (int)               - 己方城市 ID
--   targetX, targetY (int)     - 目标格坐标
--   allowDeclareWar (bool|nil) - 向后兼容可选参数，默认 false
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.StartCityRangeAttack(activePlayerID, cityID, targetX, targetY, allowDeclareWar)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 参数与己方城市校验
    if not isInteger(cityID) then
        return false, "Invalid cityID: " .. tostring(cityID), nil
    end
    if not isInteger(targetX) or not isInteger(targetY) then
        return false, "Invalid target coordinates (" .. tostring(targetX) .. "," .. tostring(targetY) .. ")", nil
    end

    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return false, "City not found or not owned by active player: " .. tostring(cityID), nil
    end

    local canStrikeNow = false
    if pCity.CanRangeStrikeNow ~= nil then
        local okNow, resNow = pcall(function() return pCity:CanRangeStrikeNow() end)
        if okNow and resNow == true then
            canStrikeNow = true
        end
    end
    if not canStrikeNow then
        return false, "City cannot range strike right now", nil
    end

    if Map == nil or Map.GetPlot == nil then
        return false, "Map global is unavailable", nil
    end
    local pTargetPlot = Map.GetPlot(targetX, targetY)
    if pTargetPlot == nil then
        return false, "Target plot out of map bounds (" .. tostring(targetX) .. "," .. tostring(targetY) .. ")", nil
    end

    -- 3. 实时读取 CITY_ATTACK_RANGE 校验射程（E-06 零缓存）
    local cx, cy = pCity:GetX(), pCity:GetY()
    local dist = Map.PlotDistance(cx, cy, targetX, targetY)
    local attackRange = getCityAttackRange()
    if dist < 1 or dist > attackRange then
        return false, "Target plot is out of city attack range", nil
    end

    -- 4. E-03 迷雾防侧信道：城防炮击目标格必须实时可见，严禁对迷雾/黑雾调用 CanRangeStrikeAt
    if pTargetPlot:IsVisible(activeTeam, false) ~= true then
        return false, "Target plot is not currently visible", nil
    end

    -- 5. 复用 H4 过滤隐形敌军，并执行 E-04 交战/宣战前置检查
    local _, enemyOnTile = CAB_Collector.InspectPlotUnits(pTargetPlot, activePlayerID)
    if enemyOnTile == nil then
        return false, "No visible non-invisible enemy unit at target plot", nil
    end

    local warOk, warErr, warPlan = checkHostileOrWarPrecondition(
        activePlayerID, pActiveTeam, enemyOnTile.owner_id, allowDeclareWar
    )
    if not warOk then
        return false, warErr, nil
    end

    -- 6. 引擎级射程/视线合法性校验（中立待宣战传 bNeedWar=false，确保失败零宣战 E-02）
    local needWar = (warPlan == nil)
    local okAt, canAt = pcall(function()
        return pCity:CanRangeStrikeAt(targetX, targetY, needWar, true)
    end)
    if not (okAt and canAt == true) then
        return false, "City cannot range strike target plot", nil
    end

    -- 7. 采集战前基线
    local _, baselineEnemyMap = CAB_Collector.GetVisibilitySummary(activePlayerID)
    local revealedBefore, revealScanRadius = captureDualCenterRevealedSet(activePlayerID, cx, cy, targetX, targetY)
    local targetCityBefore = captureTargetCitySnapshot(pTargetPlot, activePlayerID, activeTeam)

    -- 8. 提交可控显式宣战（若需要），并按 WorldView.lua:519 序列下发城防炮击
    local warDeclared, warDeclaredInfo = commitDeclareWarIfNeeded(pActiveTeam, warPlan)

    if UI ~= nil and UI.ClearSelectionList ~= nil then
        UI.ClearSelectionList()
    end
    if UI ~= nil and UI.SelectCity ~= nil then
        UI.SelectCity(pCity)
    end
    Game.SelectedCitiesGameNetMessage(
        GameMessageTypes.GAMEMESSAGE_DO_TASK,
        TaskTypes.TASK_RANGED_ATTACK,
        targetX,
        targetY
    )
    if Events ~= nil and Events.SpecificCityInfoDirty ~= nil then
        local updateType = (CityUpdateTypes and CityUpdateTypes.CITY_UPDATE_TYPE_BANNER) or 1
        pcall(Events.SpecificCityInfoDirty, activePlayerID, cityID, updateType)
    end
    if UI ~= nil and UI.ClearSelectedCities ~= nil then
        UI.ClearSelectedCities()
    end

    -- 9. 组装两段式异步结算 baselineContext
    local baselineContext = {
        settlementKind = "CITY_ATTACK",
        activePlayerID = activePlayerID,
        cityID = cityID,
        actionType = "CITY_RANGE_ATTACK",
        targetX = targetX,
        targetY = targetY,
        beforeX = cx,
        beforeY = cy,
        revealScanRadius = revealScanRadius,
        revealedBefore = revealedBefore,
        baselineEnemyMap = baselineEnemyMap,
        targetEnemyBefore = enemyOnTile,
        targetCityBefore = targetCityBefore,
        warDeclared = warDeclared,
        warDeclaredInfo = warDeclaredInfo,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.DEFAULT_UNIT_SETTLE_SEC) or 0.35,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end


--   4. BNW v1.0.3.279 真机实证 Game.CityPurchaseBuilding/Unit 经引擎消息队列跨帧生效，
--      采用与 PurchaseCityPlot 对称的 0.10s 短延迟结算可精准回读扣费、新生单位 ID 与城市摘要。
-- 输入：
--   activePlayerID (int)            - 当前人类玩家 ID
--   cityID (int)                    - 目标己方城市 ID
--   itemCategory ("BUILDING"|"UNIT"|nil) - 购买类别，默认 "BUILDING"
--   itemKeyOrId (string|int)        - 建筑/单位 Type 字符串或整数 ID
--   yieldTypeStr ("GOLD"|"FAITH"|nil)    - 货币类型，默认 "GOLD"
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.PurchaseCityItem(activePlayerID, cityID, itemCategory, itemKeyOrId, yieldTypeStr)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 基础入参、己方城市、类别与货币校验
    if not isInteger(cityID) then
        return false, "Invalid cityID: " .. tostring(cityID), nil
    end
    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return false, "City not found or not owned by active player: " .. tostring(cityID), nil
    end

    local category = (itemCategory == nil) and "BUILDING" or itemCategory
    if category ~= "BUILDING" and category ~= "UNIT" then
        return false, "Unsupported itemCategory: " .. tostring(itemCategory), nil
    end

    local yieldStr = (yieldTypeStr == nil) and "GOLD" or yieldTypeStr
    if yieldStr ~= "GOLD" and yieldStr ~= "FAITH" then
        return false, "Unsupported yieldTypeStr: " .. tostring(yieldTypeStr), nil
    end
    if YieldTypes == nil then
        return false, "YieldTypes enum is unavailable", nil
    end
    local eYield = (yieldStr == "FAITH") and YieldTypes.YIELD_FAITH or YieldTypes.YIELD_GOLD
    if eYield == nil then
        return false, "Resolved YieldType is unavailable for: " .. yieldStr, nil
    end

    -- 3. 解析建筑或单位数据库条目（支持 Type 字符串或整数 ID）
    local infoTable = nil
    if GameInfo ~= nil then
        infoTable = (category == "UNIT") and GameInfo.Units or GameInfo.Buildings
    end
    local itemId, itemType = resolveGameInfoEntry(infoTable, itemKeyOrId)
    if itemId == nil or itemType == nil then
        return false, "Unknown " .. category .. " identifier: " .. tostring(itemKeyOrId), nil
    end

    local uID = (category == "UNIT") and itemId or -1
    local bID = (category == "BUILDING") and itemId or -1

    -- 4. 参照 ProductionPopup.lua:136-161 双层 IsCanPurchase 校验与错误细分（零写入）
    local okFull, canFull = pcall(function()
        return pCity:IsCanPurchase(true, true, uID, bID, -1, eYield)
    end)
    if not (okFull and canFull == true) then
        local okRule, canRule = pcall(function()
            return pCity:IsCanPurchase(false, false, uID, bID, -1, eYield)
        end)
        if not (okRule and canRule == true) then
            return false,
                "City cannot purchase " .. itemType .. " with " .. yieldStr
                    .. " (prerequisites unmet, already owned, or not purchasable)",
                nil
        end

        local expectedCost = 0
        local balance = 0
        if yieldStr == "FAITH" then
            balance = pPlayer:GetFaith() or 0
            if category == "UNIT" then
                expectedCost = (pCity.GetUnitFaithPurchaseCost ~= nil and pCity:GetUnitFaithPurchaseCost(uID, true)) or 0
            else
                expectedCost = (pCity.GetBuildingFaithPurchaseCost ~= nil and pCity:GetBuildingFaithPurchaseCost(bID)) or 0
            end
        else
            balance = pPlayer:GetGold() or 0
            if category == "UNIT" then
                expectedCost = (pCity.GetUnitPurchaseCost ~= nil and pCity:GetUnitPurchaseCost(uID)) or 0
            else
                expectedCost = (pCity.GetBuildingPurchaseCost ~= nil and pCity:GetBuildingPurchaseCost(bID)) or 0
            end
        end

        if expectedCost > 0 and balance < expectedCost then
            return false,
                string.format(
                    "Insufficient %s to purchase %s: need %d, have %d",
                    yieldStr, itemType, expectedCost, balance
                ),
                nil
        end
        return false,
            "Cannot purchase " .. itemType .. " right now (insufficient funds, stacking conflict, or city restriction)",
            nil
    end

    -- 5. 计算预期价格、记录购买前基线，下发购买指令并刷新城市事件
    --    注：BNW 真机实证 Game.CityPurchaseBuilding/Unit 经引擎消息队列跨帧生效，
    --    返回 settlementKind = "PURCHASE_ITEM" 基线，由 IsSettlementBusy + FinalizeActionSettlement 精准回读。
    local expectedCost = 0
    if yieldStr == "FAITH" then
        if category == "UNIT" then
            expectedCost = (pCity.GetUnitFaithPurchaseCost ~= nil and pCity:GetUnitFaithPurchaseCost(uID, true)) or 0
        else
            expectedCost = (pCity.GetBuildingFaithPurchaseCost ~= nil and pCity:GetBuildingFaithPurchaseCost(bID)) or 0
        end
    else
        if category == "UNIT" then
            expectedCost = (pCity.GetUnitPurchaseCost ~= nil and pCity:GetUnitPurchaseCost(uID)) or 0
        else
            expectedCost = (pCity.GetBuildingPurchaseCost ~= nil and pCity:GetBuildingPurchaseCost(bID)) or 0
        end
    end

    local goldBefore = pPlayer:GetGold() or 0
    local faithBefore = pPlayer:GetFaith() or 0
    local beforeUnitIds = (category == "UNIT") and snapshotAliveUnitIds(pPlayer) or nil
    local beforeBuildingCount = (category == "BUILDING" and pCity.GetNumRealBuilding ~= nil)
        and (pCity:GetNumRealBuilding(bID) or 0) or 0

    if category == "UNIT" then
        Game.CityPurchaseUnit(pCity, uID, eYield)
    else
        Game.CityPurchaseBuilding(pCity, bID, eYield)
    end

    local updateType = (CityUpdateTypes and CityUpdateTypes.CITY_UPDATE_TYPE_PURCHASE) or 2
    notifySpecificCityInfoDirty(activePlayerID, cityID, updateType)

    debugLog(
        "PurchaseCityItem dispatched " .. category .. "=" .. itemType
            .. " in city=" .. tostring(cityID)
            .. " via " .. yieldStr .. " expectedCost=" .. tostring(expectedCost)
    )

    -- 6. 组装短延迟异步结算基线（与 PurchaseCityPlot / BUY_PLOT 完全对称）
    local baselineContext = {
        settlementKind = "PURCHASE_ITEM",
        activePlayerID = activePlayerID,
        cityID = cityID,
        actionType = "PURCHASE_CITY_ITEM",
        itemCategory = category,
        itemId = itemId,
        itemType = itemType,
        yieldType = yieldStr,
        expectedCost = expectedCost,
        goldBefore = goldBefore,
        faithBefore = faithBefore,
        beforeBuildingCount = beforeBuildingCount,
        beforeUnitIds = beforeUnitIds,
        cityX = pCity:GetX(),
        cityY = pCity:GetY(),
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.SetCityProduction(activePlayerID, cityID, orderCategory, itemKeyOrId, clearQueue)  [E5]
-- 做什么：为非受限己方城市设置或追加生产队列项目（建筑/单位/项目/转化），返回 SET_PRODUCTION
--         短延迟异步结算基线（联动 IsSettlementBusy / FinalizeActionSettlement 精准回读队列）。
-- 为什么：
--   1. 严格落实 E-01 / E-02，拦截傀儡/抵抗/焚城与前置未满足项目，保证零写副作用；
--   2. 参照官方 ProductionPopup.lua:133 调用 Game.CityPushOrder(pCity, eOrder, iData, false, clearQueue ~= false, true)
--      并触发 CITY_UPDATE_TYPE_PRODUCTION 脏事件；
--   3. BNW v1.0.3.279 真机实证 Game.CityPushOrder 经引擎消息队列跨帧生效，采用与
--      PurchaseCityPlot 对称的 0.10s 短延迟结算可精准回读最新生产项与队列长度。
-- 输入：
--   activePlayerID (int)       - 当前人类玩家 ID
--   cityID (int)               - 目标己方城市 ID
--   orderCategory (string)     - "BUILDING" | "UNIT" | "PROJECT" | "PROCESS"
--   itemKeyOrId (string|int)   - 目标条目的 Type 字符串或整数 ID
--   clearQueue (boolean|nil)   - 默认 true（清空原队列）；传 false 表示追加至队列末尾
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.SetCityProduction(activePlayerID, cityID, orderCategory, itemKeyOrId, clearQueue)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 基础入参、己方城市与非受限状态校验
    if not isInteger(cityID) then
        return false, "Invalid cityID: " .. tostring(cityID), nil
    end
    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return false, "City not found or not owned by active player: " .. tostring(cityID), nil
    end

    local writableOk, writableErr = checkCityDomesticWritable(pCity)
    if not writableOk then
        return false, writableErr, nil
    end

    local spec = (type(orderCategory) == "string") and ORDER_CATEGORY_SPECS[orderCategory] or nil
    if spec == nil then
        return false, "Unsupported orderCategory: " .. tostring(orderCategory), nil
    end

    local eOrder = (OrderTypes ~= nil) and OrderTypes[spec.orderKey] or nil
    if eOrder == nil then
        return false, "OrderTypes." .. spec.orderKey .. " is unavailable", nil
    end

    local infoTable = (GameInfo ~= nil) and GameInfo[spec.infoTableName] or nil
    local itemId, itemType = resolveGameInfoEntry(infoTable, itemKeyOrId)
    if itemId == nil or itemType == nil then
        return false, "Unknown " .. orderCategory .. " identifier: " .. tostring(itemKeyOrId), nil
    end

    -- 3. 引擎级可建造/可训练/可创建/可维持校验
    local checkFn = pCity[spec.checkMethod]
    if checkFn == nil then
        return false, "City check method unavailable: " .. spec.checkMethod, nil
    end
    local okCan, canOrder = pcall(function() return checkFn(pCity, itemId) end)
    if not (okCan and canOrder == true) then
        return false, "City cannot set production order for " .. itemType, nil
    end

    -- 4. 记录队列基线，参照 ProductionPopup.lua:133 下发队列指令并刷新 UI 事件
    --    注：BNW 真机实证 Game.CityPushOrder 经引擎消息队列跨帧生效，
    --    返回 settlementKind = "SET_PRODUCTION" 基线，由 IsSettlementBusy + FinalizeActionSettlement 精准回读。
    local shouldClear = (clearQueue ~= false)
    local queueLenBefore = (pCity.GetOrderQueueLength ~= nil and pCity:GetOrderQueueLength()) or 0

    Game.CityPushOrder(pCity, eOrder, itemId, false, shouldClear, true)

    local updateType = (CityUpdateTypes and CityUpdateTypes.CITY_UPDATE_TYPE_PRODUCTION) or 0
    notifySpecificCityInfoDirty(activePlayerID, cityID, updateType)

    debugLog(
        "SetCityProduction dispatched city=" .. tostring(cityID)
            .. " category=" .. orderCategory
            .. " item=" .. itemType
            .. " clearQueue=" .. tostring(shouldClear)
    )
    local baselineContext = {
        settlementKind = "SET_PRODUCTION",
        activePlayerID = activePlayerID,
        cityID = cityID,
        actionType = "SET_CITY_PRODUCTION",
        orderCategory = orderCategory,
        itemId = itemId,
        itemType = itemType,
        clearQueue = shouldClear,
        queueLenBefore = queueLenBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.PurchaseCityPlot(activePlayerID, cityID, plotX, plotY)  [E6]
-- 做什么：校验城市买地合法性并发送 Network.SendCityBuyPlot，返回 BUY_PLOT 异步结算基线。
-- 为什么：
--   1. 严格落实 E-01 / E-02 及 E-06（实时读取 GameDefines.BUY_PLOTS_DISABLED，零缓存）；
--   2. 参照官方 CityView.lua:2003, 2143 使用双层 CanBuyPlotAt 精准区分“金币不足（附报价）”
--      与“坐标不在本城合法可购范围内”；
--   3. 返回与 WP3 IsSettlementBusy / FinalizeActionSettlement 完全对齐的 BUY_PLOT 基线。
-- 输入：activePlayerID (int)、cityID (int)、plotX (int)、plotY (int)。
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.PurchaseCityPlot(activePlayerID, cityID, plotX, plotY)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. E-06 实时读取 BUY_PLOTS_DISABLED 规则开关（零缓存）
    local buyPlotsDisabled = (GameDefines and GameDefines.BUY_PLOTS_DISABLED) or 0
    if buyPlotsDisabled ~= 0 then
        return false, "Buying plots is disabled by game rules (BUY_PLOTS_DISABLED)", nil
    end

    -- 3. 基础入参、己方城市与非受限状态校验
    if not isInteger(cityID) then
        return false, "Invalid cityID: " .. tostring(cityID), nil
    end
    if not isInteger(plotX) or not isInteger(plotY) then
        return false, "Invalid plot coordinates (" .. tostring(plotX) .. "," .. tostring(plotY) .. ")", nil
    end

    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return false, "City not found or not owned by active player: " .. tostring(cityID), nil
    end

    local writableOk, writableErr = checkCityDomesticWritable(pCity)
    if not writableOk then
        return false, writableErr, nil
    end

    local pPlot = resolvePlotFromCoords(plotX, plotY)
    if pPlot == nil then
        return false, "Target plot out of map bounds (" .. tostring(plotX) .. "," .. tostring(plotY) .. ")", nil
    end

    -- 4. 参照 CityView.lua:2003, 2143 双层 CanBuyPlotAt 校验与错误细分
    local okBuyNow, canBuyNow = pcall(function()
        return pCity:CanBuyPlotAt(plotX, plotY, false)
    end)
    if not (okBuyNow and canBuyNow == true) then
        local okIgnore, canIgnoreCost = pcall(function()
            return pCity:CanBuyPlotAt(plotX, plotY, true)
        end)
        if okIgnore and canIgnoreCost == true then
            local cost = (pCity.GetBuyPlotCost ~= nil and pCity:GetBuyPlotCost(plotX, plotY)) or 0
            local goldNow = pPlayer:GetGold() or 0
            return false,
                string.format(
                    "Insufficient gold to purchase plot (%d,%d): need %d, have %d",
                    plotX, plotY, cost, goldNow
                ),
                nil
        end
        return false,
            string.format(
                "Plot (%d,%d) is not within valid purchasable range for city %d",
                plotX, plotY, cityID
            ),
            nil
    end

    -- 5. 记录买地前基线并下发 Network.SendCityBuyPlot（若城市界面打开则安全刷新）
    local goldBefore = pPlayer:GetGold() or 0
    local expectedCost = (pCity.GetBuyPlotCost ~= nil and pCity:GetBuyPlotCost(plotX, plotY)) or 0

    Network.SendCityBuyPlot(cityID, plotX, plotY)

    if UI ~= nil and UI.IsCityScreenUp ~= nil and UI.UpdateCityScreen ~= nil then
        local okUp, isUp = pcall(UI.IsCityScreenUp)
        if okUp and isUp == true then
            pcall(UI.UpdateCityScreen)
        end
    end

    debugLog(
        "PurchaseCityPlot dispatched city=" .. tostring(cityID)
            .. " plot=(" .. tostring(plotX) .. "," .. tostring(plotY) .. ")"
            .. " expectedCost=" .. tostring(expectedCost)
    )

    -- 6. 组装短延迟异步结算基线（与 WP3 IsSettlementBusy / FinalizeActionSettlement 无缝衔接）
    local baselineContext = {
        settlementKind = "BUY_PLOT",
        activePlayerID = activePlayerID,
        cityID = cityID,
        actionType = "PURCHASE_CITY_PLOT",
        targetX = plotX,
        targetY = plotY,
        goldBefore = goldBefore,
        expectedCost = expectedCost,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 向核心结算注册表注册 CITY_ATTACK / BUY_PLOT / PURCHASE_ITEM / SET_PRODUCTION
-- -----------------------------------------------------------------------------
Core.RegisterSettlementHandler("CITY_ATTACK", {
    isBusy = function(_, baselineContext)
        local pTargetPlot = resolvePlotFromCoords(baselineContext.targetX, baselineContext.targetY)
        if pTargetPlot ~= nil and safeCallBool(pTargetPlot, "IsFighting") then
            return true
        end
        return false
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local activePlayerID = baselineContext.activePlayerID
        local pCity = (pPlayer ~= nil and isInteger(baselineContext.cityID))
            and pPlayer:GetCityByID(baselineContext.cityID) or nil
        local cityAfter = CAB_Collector.SerializeCitySummary(pCity)

        local centerX = baselineContext.targetX or baselineContext.beforeX
        local centerY = baselineContext.targetY or baselineContext.beforeY
        local deltaObs = collectDeltaObservation(baselineContext, activePlayerID, centerX, centerY, true)

        local result = {
            __is_object = true,
            executed = true,
            action_type = baselineContext.actionType or "CITY_RANGE_ATTACK",
            city_id = baselineContext.cityID,
            city_after = cityAfter,
            target_x = baselineContext.targetX,
            target_y = baselineContext.targetY,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
            delta_observation = deltaObs,
        }
        attachWarDeclaredFields(result, baselineContext)
        return result
    end,
})

Core.RegisterSettlementHandler("BUY_PLOT", {
    isBusy = function(_, baselineContext)
        local tx, ty = resolveBuyPlotCoords(baselineContext)
        local pTargetPlot = resolvePlotFromCoords(tx, ty)
        if pTargetPlot == nil then
            return false
        end
        return pTargetPlot:GetOwner() ~= baselineContext.activePlayerID
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local activePlayerID = baselineContext.activePlayerID
        local tx, ty = resolveBuyPlotCoords(baselineContext)
        local pTargetPlot = resolvePlotFromCoords(tx, ty)
        local newOwner = (pTargetPlot ~= nil) and pTargetPlot:GetOwner() or -1
        local purchased = isInteger(activePlayerID) and (newOwner == activePlayerID)

        local goldBefore = (type(baselineContext.goldBefore) == "number") and baselineContext.goldBefore or 0
        local goldAfter = (pPlayer ~= nil and pPlayer.GetGold ~= nil)
            and (pPlayer:GetGold() or goldBefore) or goldBefore
        local expectedCost = (type(baselineContext.expectedCost) == "number")
            and baselineContext.expectedCost or 0
        local costPaid = math.max(0, goldBefore - goldAfter)

        local errorReason = nil
        if not purchased then
            if timedOut then
                errorReason = "Plot ownership did not transfer to active player before settlement timeout"
            else
                errorReason = "Plot ownership did not transfer to active player"
            end
        end

        return {
            __is_object = true,
            purchased = purchased,
            error_reason = errorReason,
            city_id = baselineContext.cityID,
            x = tx,
            y = ty,
            cost_paid = costPaid,
            expected_cost = expectedCost,
            gold_before = goldBefore,
            gold_after = goldAfter,
            new_owner_id = newOwner,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

Core.RegisterSettlementHandler("PURCHASE_ITEM", {
    isBusy = function(pPlayer, baselineContext)
        local pCity = isInteger(baselineContext.cityID) and pPlayer:GetCityByID(baselineContext.cityID) or nil
        if pCity == nil then
            return false
        end
        local applied = isCityPurchaseApplied(pPlayer, pCity, baselineContext)
        return not applied
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local pCity = (pPlayer ~= nil and isInteger(baselineContext.cityID))
            and pPlayer:GetCityByID(baselineContext.cityID) or nil
        local category = baselineContext.itemCategory or "BUILDING"
        local yieldStr = baselineContext.yieldType or "GOLD"
        local purchased, spawnedId = isCityPurchaseApplied(pPlayer, pCity, baselineContext)
        local expectedCost = (type(baselineContext.expectedCost) == "number")
            and baselineContext.expectedCost or 0

        local errorReason = nil
        if not purchased then
            if timedOut then
                errorReason = "City purchase did not apply before settlement timeout"
            else
                errorReason = "City purchase did not apply"
            end
        end

        local resultDto = {
            __is_object = true,
            purchased = purchased,
            error_reason = errorReason,
            city_id = baselineContext.cityID,
            item_category = category,
            item_type = baselineContext.itemType,
            yield_type = yieldStr,
            cost_paid = 0,
            expected_cost = expectedCost,
            city_summary_after = (pCity ~= nil) and CAB_Collector.SerializeCitySummary(pCity) or nil,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }

        if yieldStr == "FAITH" then
            local faithBefore = (type(baselineContext.faithBefore) == "number") and baselineContext.faithBefore or 0
            local faithAfter = (pPlayer ~= nil and pPlayer.GetFaith ~= nil)
                and (pPlayer:GetFaith() or faithBefore) or faithBefore
            resultDto.cost_paid = math.max(0, faithBefore - faithAfter)
            resultDto.faith_before = faithBefore
            resultDto.faith_after = faithAfter
        else
            local goldBefore = (type(baselineContext.goldBefore) == "number") and baselineContext.goldBefore or 0
            local goldAfter = (pPlayer ~= nil and pPlayer.GetGold ~= nil)
                and (pPlayer:GetGold() or goldBefore) or goldBefore
            resultDto.cost_paid = math.max(0, goldBefore - goldAfter)
            resultDto.gold_before = goldBefore
            resultDto.gold_after = goldAfter
        end

        if category == "UNIT" then
            resultDto.spawned_unit_id = spawnedId
        end

        return resultDto
    end,
})

Core.RegisterSettlementHandler("SET_PRODUCTION", {
    isBusy = function(pPlayer, baselineContext)
        local pCity = isInteger(baselineContext.cityID) and pPlayer:GetCityByID(baselineContext.cityID) or nil
        if pCity == nil then
            return false
        end
        return not isCityProductionApplied(pCity, baselineContext)
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local pCity = (pPlayer ~= nil and isInteger(baselineContext.cityID))
            and pPlayer:GetCityByID(baselineContext.cityID) or nil
        local applied = isCityProductionApplied(pCity, baselineContext)
        local summaryAfter = (pCity ~= nil) and CAB_Collector.SerializeCitySummary(pCity) or nil
        local currentProduction = (summaryAfter ~= nil and summaryAfter.current_production) or "NONE"
        local turnsLeft = (summaryAfter ~= nil and summaryAfter.turns_left)
            or ((pCity ~= nil and pCity.GetProductionTurnsLeft ~= nil) and (pCity:GetProductionTurnsLeft() or 0) or 0)
        local queueLen = (pCity ~= nil and pCity.GetOrderQueueLength ~= nil) and (pCity:GetOrderQueueLength() or 0) or 0

        local errorReason = nil
        if not applied then
            if timedOut then
                errorReason = "City production order did not apply before settlement timeout"
            else
                errorReason = "City production order did not apply"
            end
        end

        return {
            __is_object = true,
            executed = applied,
            error_reason = errorReason,
            city_id = baselineContext.cityID,
            order_category = baselineContext.orderCategory,
            item_type = baselineContext.itemType,
            clear_queue = (baselineContext.clearQueue ~= false),
            current_production = currentProduction,
            turns_left = turnsLeft,
            order_queue_length = queueLen,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})
