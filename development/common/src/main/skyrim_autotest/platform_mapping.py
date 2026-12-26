"""Candidate mappings; an operator must qualify their exact live semantics."""


def operations():
    fields = {
        'state.read': ['world.ready'],
        'player.read': ['player.health.points', 'actor.reference', 'actor.base', 'actor.sex',
                        'actor.race', 'actor.loaded3D', 'actor.weight'],
        'world.read': ['gameFrames.advanced', 'gameFrames.delta',
                       'save.completed', 'save.ownedByAttempt', 'save.essSha256', 'save.skseSha256',
                       'lifecycle.worldReady', 'lifecycle.pidChanged', 'lifecycle.generationChanged',
                       'lifecycle.oldReferenceTagsInvalidated', 'alchemy.effects.0.runtimeId', 'alchemy.runtimeId', 'alchemy.poison', 'alchemy.hostile', 'alchemy.food',
                       'alchemy.effectCount', 'alchemy.effects', 'alchemy.hasDetrimentalEffect',
                       'actor.identity.plugin','actor.identity.localId','scene.node.available','scene.node.worldBound.radius.gameUnits',
                       'skeleton.leftThigh.node.available','skeleton.rightThigh.node.available','physics.capture.available',
                       'physics.contacts.sample.available','physics.contacts.sample.phase',
                       'form.runtimeId', 'hand.occupied', 'hand.reference.id',
                       'hand.quantity.items', 'hand.item.plugin', 'hand.item.localId', 'hand.matchesRequestedReference',
                       'hand.item.runtimeCreated','hand.item.runtimeId','hand.item.sourceFilePolicy','hand.matchesRequestedItem',
                       'hand.continuousHold.seconds', 'inventory.entries', 'inventory.quantity.items',
                       'reference.existsInLoadedWorld', 'reference.id', 'reference.quantity.items',
                       'reference.item.plugin', 'reference.item.localId', 'actor.reference', 'actor.base',
                       'reference.item.runtimeCreated','reference.item.runtimeId','reference.item.sourceFilePolicy',
                       'actor.sex', 'actor.race', 'actor.loaded3D', 'actor.weight',
                       'actor.movementEnabled','actor.aiEnabled','actor.collisionsEnabled','actor.aggression',
                       'actorBase.sex', 'actorBase.race', 'morph.value',
                         ],
        'controller.perform': ['inputIssued','gripExchange.singlePublication'], 'object.perform': ['action.admitted','action.completed',
            'fixture.status', 'fixture.creationId', 'actor.reference', 'actor.base', 'actor.race', 'actor.loaded3D',
            'preparation.completed', 'actor.displayName', 'fixture.registryIdentityMatch', 'fixture.dontMove',
            'fixture.wornArmorItemCount', 'fixture.equippedWeaponCount',
            'fixture.actor.prepared','fixture.actor.movementEnabled','fixture.actor.pushCompleted',
            'fixture.actor.created','camera.framing.completed','camera.target.inFrame','photo.saved','photo.decoded',
            'photo.configuration.matchesReadback','photo.camera.matchesReadback','photo.target.inFrame','photo.hud.hidden',
            'camera.restored','hud.restored'], 'input.perform': [],
        'menu.read': ['menu.open', 'menu.flagsAvailable', 'menu.pausesGame', 'menu.freezeFramePause',
                      'menu.worldPaused', 'menu.selection.status', 'menu.selection.formId', 'menu.selection.reason',
                      'menu.sampleId', 'menu.inputBlocked', 'menu.activation.scancode', 'menu.item.formId',
                      'menu.worldCellFormId', 'menu.transitionControls.open.scancode', 'menu.transitionControls.close.scancode',
                      'menu.navigation.status', 'menu.navigation.reason', 'menu.navigation.layout', 'menu.navigation.focus',
                      'menu.navigation.reportedMovieVersion', 'menu.navigation.category.index', 'menu.navigation.category.flag',
                      'menu.navigation.category.entries', 'menu.navigation.rows', 'menu.navigation.selectedOrdinal',
                      'menu.navigation.firstVisibleOrdinal',
                      'menu.item.ownerFormId', 'menu.item.formType', 'menu.item.count', 'menu.item.food', 'menu.item.poison']
    }
    # Explicit SE domain actions retain measured effects and their mechanism.
    # Publishing these fields is source support, not live platform qualification.
    fields['input.perform'].extend([
        'gameplay.completed', 'movement.distanceGameUnits', 'pickup.quantityDeltaItems',
        'inventory.open', 'equipment.equipped', 'equipment.mechanism', 'weapon.drawn',
        'combat.healthDeltaPoints', 'combat.targetAlive', 'combat.attackInputs', 'combat.matchedPlayerHitObserved',
        'combat.engineHit.event.sourceForm', 'combat.engineHit.event.causeForm', 'combat.engineHit.event.targetForm',
        'combat.engineHit.event.projectileForm', 'combat.engineHit.event.flags', 'combat.engineHit.event.powerAttack',
        'combat.engineHit.event.sneakAttack', 'combat.engineHit.event.bashAttack', 'combat.engineHit.event.blocked',
        'inventory.consumed', 'inventory.itemFormId', 'inventory.beforeCount', 'inventory.afterCount',
        'inventory.quantityDeltaItems', 'inventory.paused', 'inventory.worldCellFormId',
        'inventory.activation',
        'inventory.navigation.selected', 'inventory.navigation.categoryFlag', 'inventory.navigation.inputCount'])
    fields['object.perform'].extend(['gameplay.completed', 'fixture.created', 'fixture.reference', 'fixture.base'])
    fields['input.perform'].extend(['wait.completed', 'wait.nativeCompleted', 'wait.requestedGameHours',
                                   'wait.elapsedGameHours', 'wait.clockDisagreementGameHours',
                                   'wait.before.daysPassed', 'wait.after.daysPassed',
                                   'wait.before.gameHour', 'wait.after.gameHour',
                                   'wait.before.cellFormId', 'wait.after.cellFormId'])
    fields['world.read'].extend(['calendar.daysPassed', 'calendar.gameHour', 'calendar.cellFormId'])
    fields['controller.perform'].extend([
        'controllerButton.hand', 'controllerButton.button', 'controllerButton.worldGeneration',
        'controllerButton.requestedHoldSeconds', 'controllerButton.pressObserved', 'controllerButton.releaseObserved',
        'controllerMotion.hand', 'controllerMotion.completed', 'controllerMotion.durationMs',
        *(f'controllerMotion.worldObservation.{phase}DisplacementGameUnits.{role}'
          for phase in ('endpoint', 'return') for role in ('left', 'right', 'head')),
        'meleeObservation.actorTag', 'meleeObservation.reference', 'meleeObservation.base',
        'meleeObservation.healthChangePoints', 'meleeObservation.before.healthPoints',
        'meleeObservation.after.healthPoints', 'meleeObservation.before.alive', 'meleeObservation.after.alive',
    ])
    fields['world.read'].extend(['gameplay.completed', 'player.currentHealthPoints', 'inventory.open',
                                 'item.runtimeId', 'item.quantityItems', 'item.equipped',
                                 'equipment.right', 'equipment.left', 'equipment.ammo'])
    fields['world.read'].extend([
        'playerEquipment.worldGeneration', 'playerEquipment.weaponState',
        'playerEquipment.settledDrawn', 'playerEquipment.settledSheathed',
        *(f'playerEquipment.{slot}{suffix}' for slot in ('left', 'right', 'ammo')
          for suffix in ('', '.formId', '.formType')),
    ])
    persistence = ['save.ownedPairCount', 'save.actorWitnessCount', 'save.actorRemapWitnessCount',
                   'save.worldReady', 'load.completed', 'load.sameProcess', 'load.actorWitnessCount']
    fields['object.perform'].extend(['save.completed', 'lifecycle.worldReady', *persistence])
    fields['world.read'].extend([*persistence, 'actor.sameRunCreationWitnessCount',
                                 'actor.persistentSaveWitnessAvailable'])
    from .legacy_adapters import selectors
    for adapter in dict.fromkeys(selectors().values()):
        fields['world.read'].extend(getattr(adapter, 'WORLD_FIELDS', ()))
    result = {}
    for op, names in fields.items():
        args = {'operation': op}
        if op in ('world.read', 'controller.perform', 'object.perform', 'input.perform', 'menu.read'):
            args['request'] = {'$parameter': 'request'}
        result[op] = {'tool': 'platform', 'args': args, 'fields': {name: name for name in names}}
    return result
