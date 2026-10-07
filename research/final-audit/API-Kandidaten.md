# Vollständiger API-Kandidatenindex

Stand 2026-10-06. Automatisch aus dem lokalen Namens-/Signaturinventar erzeugt und gegen die öffentliche Liste abgeglichen. Alle Zeilen sind Planungsdatensätze; kein Aufruf wurde damit fachlich abgenommen. F01–F35 beziehen sich auf den Hauptplan und den verbindlichen Prüfanhang.

Legende: D = öffentlicher API-Listeneintrag und Runtime; R = nur Runtime. Die konkrete Signatur mit Overloads steht unter demselben Modul/Namen in [runtime-details.json](runtime-details.json).

## import_api (22)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `ImportAlembic` | F28 | D | domain_candidate |
| `ImportAsGraphic` | F18 | D | domain_candidate |
| `ImportAsGraphicW` | F18 | D | domain_candidate |
| `ImportAvatar` | F14 | D | domain_candidate |
| `ImportAvatarMeasurement` | F15 | D | domain_candidate |
| `ImportFBX` | F28 | D | domain_candidate |
| `ImportFBXW` | F28 | D | domain_candidate |
| `ImportFile` | F28 | D | domain_candidate |
| `ImportFileW` | F28 | D | domain_candidate |
| `ImportGraphicStyleFromImage` | F18 | D | domain_candidate |
| `ImportMeasurement` | F15 | D | domain_candidate |
| `ImportOBJ` | F28 | D | domain_candidate |
| `ImportOBJW` | F28 | D | domain_candidate |
| `ImportPose` | F14 | D | domain_candidate |
| `ImportPoseW` | F14 | D | domain_candidate |
| `ImportSMP` | F15 | D | domain_candidate |
| `ImportSMPW` | F15 | D | domain_candidate |
| `ImportTrim` | F19 | D | domain_candidate |
| `ImportZpac` | F01 | D | domain_candidate |
| `ImportZprj` | F01 | D | domain_candidate |
| `ImportZprjW` | F01 | D | domain_candidate |
| `~ImportAPIInterface` | F30 | R | binding_internal_do_not_expose |

## export_api (40)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `ExportAVT` | F14 | D | domain_candidate |
| `ExportAVTW` | F14 | D | domain_candidate |
| `ExportAlembic` | F28 | D | domain_candidate |
| `ExportAlembicW` | F28 | D | domain_candidate |
| `ExportAnimationVideo` | F26 | D | domain_candidate |
| `ExportAnimationVideoW` | F26 | D | domain_candidate |
| `ExportCustomViewSnapshot` | F27 | D | domain_candidate |
| `ExportCustomViewSnapshotW` | F27 | D | domain_candidate |
| `ExportFBX` | F28 | D | domain_candidate |
| `ExportFBXW` | F28 | D | domain_candidate |
| `ExportOBJ` | F28 | D | domain_candidate |
| `ExportOBJW` | F28 | D | domain_candidate |
| `ExportPose` | F14 | D | domain_candidate |
| `ExportPoseW` | F14 | D | domain_candidate |
| `ExportRenderingImageForCustomView` | F27 | R | domain_candidate |
| `ExportRenderingImageForZcmrFile` | F27 | R | domain_candidate |
| `ExportSnapshot2D` | F03 | D | domain_candidate |
| `ExportSnapshot3D` | F27 | D | domain_candidate |
| `ExportSnapshot3DW` | F27 | D | domain_candidate |
| `ExportStdViewImage` | F27 | R | domain_candidate |
| `ExportThumbnail3D` | F27 | D | domain_candidate |
| `ExportThumbnail3DW` | F27 | D | domain_candidate |
| `ExportTopStitchStyle` | F20 | R | domain_candidate |
| `ExportTurntableImages` | F27 | D | domain_candidate |
| `ExportTurntableImagesW` | F27 | D | domain_candidate |
| `ExportTurntableVideo` | F27 | D | domain_candidate |
| `ExportTurntableVideoW` | F27 | D | domain_candidate |
| `ExportUSD` | F28 | D | domain_candidate |
| `ExportUSDW` | F28 | D | domain_candidate |
| `ExportZCMR` | F27 | D | domain_candidate |
| `ExportZPac` | F01 | D | domain_candidate |
| `ExportZPacW` | F01 | D | domain_candidate |
| `ExportZPrj` | F01 | D | domain_candidate |
| `ExportZPrjW` | F01 | D | domain_candidate |
| `GenerateZcmrFrom3DWindow` | F27 | D | domain_candidate |
| `GetAvatarCount` | F14 | D | domain_candidate |
| `GetAvatarGenderList` | F14 | D | domain_candidate |
| `GetAvatarNameList` | F14 | D | domain_candidate |
| `GetAvatarNameListW` | F14 | D | domain_candidate |
| `~ExportAPIInterface` | F30 | R | binding_internal_do_not_expose |

## pattern_api (197)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `ActivateAllPatterns` | F08 | R | domain_candidate |
| `AddButtonHoleToPattern` | F21 | R | domain_candidate |
| `AddButtonToPattern` | F21 | R | domain_candidate |
| `AddGradingSize` | F33 | R | conditional_authoring_candidate |
| `AddGradingSizeGroup` | F33 | R | conditional_authoring_candidate |
| `AddGraphicStyleToPattern` | F18 | R | domain_candidate |
| `AddSeamlinePairGroup` | F06 | D | domain_candidate |
| `AddSeamlinePairGroupPartial` | F06 | R | domain_candidate |
| `AddSeamlineTopstitch` | F20 | D | domain_candidate |
| `AddSegmentTopstitch` | F20 | D | domain_candidate |
| `AttachPatternToAvatarMeasure` | F15 | R | domain_candidate |
| `ConvertPatternJSONToCPX` | F28 | R | domain_candidate |
| `ConvertToBaseLine` | F05 | D | domain_candidate |
| `ConvertToInternalLine` | F05 | D | domain_candidate |
| `CopyPatternPieceMove` | F05 | D | domain_candidate |
| `CopyPatternPiecePos` | F05 | D | domain_candidate |
| `CreateBaseShapeWithPoints` | F04 | D | domain_candidate |
| `CreateInternalShapeWithPoints` | F04 | D | domain_candidate |
| `CreatePatternWithPoints` | F04 | D | domain_candidate |
| `CutPatternAlongInternalShapes` | F05 | R | domain_candidate |
| `DeleteLine` | F05 | D | domain_candidate |
| `DeletePatternPiece` | F05 | D | domain_candidate |
| `DeletePoint` | F05 | D | domain_candidate |
| `DistribueInternalLinesbetweenSegments` | F05 | D | domain_candidate |
| `DistributeButtonPairsOnEdge` | F21 | R | domain_candidate |
| `ExportObjectBrowserMaterialsList` | F35 | D | domain_candidate |
| `ExportPatternCPX` | F28 | R | domain_candidate |
| `ExportPatternJSON` | F28 | D | domain_candidate |
| `FitPatternUVToUDIM` | F25 | R | domain_candidate |
| `FlipPatternNormal` | F05 | R | domain_candidate |
| `FlipPatternPiece` | F05 | D | domain_candidate |
| `GetAddlThicknessCollisionValue` | F10 | D | domain_candidate |
| `GetAllPatternToAvatarMeasures` | F15 | R | domain_candidate |
| `GetAllStitchProperty` | F20 | D | domain_candidate |
| `GetArrangementList` | F07 | D | domain_candidate |
| `GetArrangementOfPattern` | F07 | D | domain_candidate |
| `GetArrangementOfPatternW` | F07 | D | domain_candidate |
| `GetBackUVExpansion` | F25 | D | domain_candidate |
| `GetBoundingBoxOfPattern` | F02 | D | domain_candidate |
| `GetBoundingBoxOfPatternW` | F02 | D | domain_candidate |
| `GetButtonGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `GetButtonHoleGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `GetGradingSizeQuantityMix` | F33 | R | conditional_authoring_candidate |
| `GetGradingSizeTotalQuantity` | F33 | R | conditional_authoring_candidate |
| `GetGraphicGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `GetGraphicGradingScaleRatios` | F33 | R | conditional_authoring_candidate |
| `GetHiResTolerance` | F02 | R | domain_candidate |
| `GetLineLength` | F02 | D | domain_candidate |
| `GetLinkedPatternIndex` | F02 | D | domain_candidate |
| `GetLinkedPatternLists` | F02 | R | domain_candidate |
| `GetMeshCountByType` | F24 | D | domain_candidate |
| `GetMeshCountByTypeW` | F24 | D | domain_candidate |
| `GetParticleDistanceOfPattern` | F10 | D | domain_candidate |
| `GetParticleDistanceOfPatternW` | F10 | D | domain_candidate |
| `GetPatternArchiveState` | F08 | R | domain_candidate |
| `GetPatternAssignedTopstitch` | F20 | D | domain_candidate |
| `GetPatternAssignedTopstitchCount` | F20 | D | domain_candidate |
| `GetPatternAssignedTopstitchCurvedLength` | F20 | D | domain_candidate |
| `GetPatternAssignedTopstitchStyle` | F20 | D | domain_candidate |
| `GetPatternAssignedTopstitchStyleIndex` | F20 | D | domain_candidate |
| `GetPatternAssignedTopstitchZOffset` | F20 | D | domain_candidate |
| `GetPatternBaselinePoints` | F02 | R | domain_candidate |
| `GetPatternComponents` | F02 | R | domain_candidate |
| `GetPatternCount` | F02 | D | domain_candidate |
| `GetPatternEdgeToAvatarMeasureAttachment` | F15 | R | domain_candidate |
| `GetPatternGroupsBySeamlineConnectivity` | F06 | R | domain_candidate |
| `GetPatternIndex` | F02 | D | domain_candidate |
| `GetPatternIndexFrom2DView` | F02 | D | domain_candidate |
| `GetPatternIndexFrom3DView` | F02 | D | domain_candidate |
| `GetPatternIndexW` | F02 | D | domain_candidate |
| `GetPatternInformation` | F02 | D | domain_candidate |
| `GetPatternInformationW` | F02 | D | domain_candidate |
| `GetPatternInputInformation` | F02 | D | domain_candidate |
| `GetPatternInputInformationW` | F02 | D | domain_candidate |
| `GetPatternInternalShapePoints` | F02 | R | domain_candidate |
| `GetPatternLayer` | F10 | D | domain_candidate |
| `GetPatternLineInfo` | F02 | R | domain_candidate |
| `GetPatternOnBodyDetails` | F02 | R | domain_candidate |
| `GetPatternOutlinePoints` | F02 | R | domain_candidate |
| `GetPatternPieceArea` | F02 | D | domain_candidate |
| `GetPatternPieceCategory` | F35 | D | domain_candidate |
| `GetPatternPieceClassification` | F35 | D | domain_candidate |
| `GetPatternPieceFabricIndex` | F16 | D | domain_candidate |
| `GetPatternPieceGrainDirection` | F10 | D | domain_candidate |
| `GetPatternPieceName` | F02 | D | domain_candidate |
| `GetPatternPiecePos` | F02 | D | domain_candidate |
| `GetPatternPieceSolidifyStrengthen` | F08 | D | domain_candidate |
| `GetPatternPointGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `GetPatternSize` | F02 | D | domain_candidate |
| `GetPatternToAvatarMeasureByAvatar` | F15 | R | domain_candidate |
| `GetPatternToAvatarMeasureByMeasures` | F15 | R | domain_candidate |
| `GetPatternToAvatarMeasureByPatterns` | F15 | R | domain_candidate |
| `GetPatternUVSpace` | F25 | R | domain_candidate |
| `GetPatternsAttachedToAvatarMeasures` | F15 | R | domain_candidate |
| `GetPinListSize` | F12 | D | domain_candidate |
| `GetSeamlinePairGroupCount` | F06 | D | domain_candidate |
| `GetSeamlinePairGroupIndexFromName` | F06 | D | domain_candidate |
| `GetSeamlinePairGroupIndexFromNameW` | F06 | D | domain_candidate |
| `GetSeamlinePairGroupListInPattern` | F06 | D | domain_candidate |
| `GetSeamlinePairGroupName` | F06 | D | domain_candidate |
| `GetSeamlinePairGroupNameW` | F06 | D | domain_candidate |
| `GetSelectedPattern` | F02 | D | domain_candidate |
| `GetSelectedPatternViaIndex` | F02 | D | domain_candidate |
| `GetShrinkagePercentage` | F10 | D | domain_candidate |
| `GetShrinkagePercentageW` | F10 | D | domain_candidate |
| `GetSideUVExpansion` | F25 | D | domain_candidate |
| `GetTopstitchStyleList` | F20 | D | domain_candidate |
| `GetTopstitchStyleModelType` | F20 | D | domain_candidate |
| `GetUnusedSinglePatterns` | F02 | R | domain_candidate |
| `ImportGradeRuleToSizeGroup` | F33 | R | conditional_authoring_candidate |
| `ImportPatternCPX` | F28 | R | domain_candidate |
| `ImportPatternJSON` | F28 | D | domain_candidate |
| `ImportTopStitchStyle` | F20 | D | domain_candidate |
| `InstancePatternPiece` | F05 | D | domain_candidate |
| `InstancePatternPieceWithPatternName` | F05 | D | domain_candidate |
| `IsPatternAssignedTopstitchCurved` | F20 | D | domain_candidate |
| `IsPatternAssignedTopstitchCurvedRightAngled` | F20 | D | domain_candidate |
| `IsPatternAssignedTopstitchExtendEnd` | F20 | D | domain_candidate |
| `IsPatternAssignedTopstitchExtendStart` | F20 | D | domain_candidate |
| `IsPatternPieceSolidify` | F08 | D | domain_candidate |
| `LayerClonePatternPieceMove` | F05 | D | domain_candidate |
| `LayerClonePatternPiecePos` | F05 | D | domain_candidate |
| `MergeSewnPatterns` | F05 | R | domain_candidate |
| `MoveNonFabricObjectsToUVSpace` | F25 | R | domain_candidate |
| `MovePatternPoint` | F05 | D | domain_candidate |
| `MovePatternToUVSpace` | F25 | R | domain_candidate |
| `MovePatternsToUVSpace` | F25 | R | domain_candidate |
| `OffsetAsInternalLine` | F05 | D | domain_candidate |
| `PlaceButtonPairsOnEdge` | F21 | R | domain_candidate |
| `RemoveAllPins` | F12 | D | domain_candidate |
| `RemovePin` | F12 | D | domain_candidate |
| `SelectPatternViaIndex` | F02 | D | domain_candidate |
| `SelectPatternViaName` | F02 | D | domain_candidate |
| `SetAddlThicknessCollision` | F10 | D | domain_candidate |
| `SetArrangement` | F07 | D | domain_candidate |
| `SetArrangementOrientation` | F07 | D | domain_candidate |
| `SetArrangementPosition` | F07 | D | domain_candidate |
| `SetArrangementShapeStyle` | F07 | D | domain_candidate |
| `SetArrangementShapeStyleW` | F07 | D | domain_candidate |
| `SetBackUVExpansion` | F25 | D | domain_candidate |
| `SetButtonGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `SetButtonHoleGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `SetGradingPairedAvatar` | F33 | R | conditional_authoring_candidate |
| `SetGradingPairedAvatarFromFile` | F33 | R | conditional_authoring_candidate |
| `SetGradingPairedAvatarSizing` | F33 | R | conditional_authoring_candidate |
| `SetGradingSizeQuantityMix` | F33 | R | conditional_authoring_candidate |
| `SetGraphicGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `SetGraphicGradingScaleRatios` | F33 | R | conditional_authoring_candidate |
| `SetHeightShrinkagePercentage` | F10 | D | domain_candidate |
| `SetHiResTolerance` | F05 | R | domain_candidate |
| `SetMeshType` | F24 | D | domain_candidate |
| `SetMeshTypeW` | F24 | D | domain_candidate |
| `SetParticleDistanceOfPattern` | F10 | D | domain_candidate |
| `SetParticleDistanceOfPatterns` | F10 | D | domain_candidate |
| `SetPatternArchiveState` | F08 | R | domain_candidate |
| `SetPatternAssignedTopstitchCurved` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchCurvedLength` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchCurvedRightAngled` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchExtendEnd` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchExtendStart` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchStyle` | F20 | D | domain_candidate |
| `SetPatternAssignedTopstitchZOffset` | F20 | D | domain_candidate |
| `SetPatternEdgeToAvatarMeasure` | F15 | R | domain_candidate |
| `SetPatternFreeze` | F08 | D | domain_candidate |
| `SetPatternHide3D` | F08 | D | domain_candidate |
| `SetPatternLayer` | F10 | D | domain_candidate |
| `SetPatternLock` | F05 | D | domain_candidate |
| `SetPatternPieceCategory` | F35 | D | domain_candidate |
| `SetPatternPieceClassification` | F35 | D | domain_candidate |
| `SetPatternPieceElastic` | F10 | D | domain_candidate |
| `SetPatternPieceElasticSegmentLength` | F10 | D | domain_candidate |
| `SetPatternPieceElasticStrength` | F10 | D | domain_candidate |
| `SetPatternPieceElasticStrengthRatio` | F10 | D | domain_candidate |
| `SetPatternPieceElasticTotalLength` | F10 | D | domain_candidate |
| `SetPatternPieceFabricIndex` | F16 | D | domain_candidate |
| `SetPatternPieceGrainDirection` | F10 | D | domain_candidate |
| `SetPatternPieceMove` | F05 | D | domain_candidate |
| `SetPatternPieceName` | F05 | D | domain_candidate |
| `SetPatternPiecePos` | F05 | D | domain_candidate |
| `SetPatternPieceSametapingWidth` | F10 | D | domain_candidate |
| `SetPatternPieceSeamtaping` | F10 | D | domain_candidate |
| `SetPatternPieceShirring` | F10 | D | domain_candidate |
| `SetPatternPieceShirringExtend` | F10 | D | domain_candidate |
| `SetPatternPieceShirringHeight` | F10 | D | domain_candidate |
| `SetPatternPieceShirringInterval` | F10 | D | domain_candidate |
| `SetPatternPieceSolidify` | F08 | D | domain_candidate |
| `SetPatternPieceSolidifyStrengthen` | F08 | D | domain_candidate |
| `SetPatternPointsGradingPositionOffsets` | F33 | R | conditional_authoring_candidate |
| `SetPatternStrengthen` | F08 | D | domain_candidate |
| `SetSideUVExpansion` | F25 | D | domain_candidate |
| `SetTopstitchStyleModelType` | F20 | D | domain_candidate |
| `SetWidthShrinkagePercentage` | F10 | D | domain_candidate |
| `SymmetryPatternPiece` | F05 | D | domain_candidate |
| `SymmetryPatternPieceWithPatternName` | F05 | D | domain_candidate |
| `TraceBaselineAsInternalShape` | F05 | R | domain_candidate |
| `UnfoldPatternPiece` | F05 | D | domain_candidate |
| `UnfoldPatternPieceWithPatternName` | F05 | D | domain_candidate |

## fabric_api (112)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `AddFabric` | F16 | D | domain_candidate |
| `AddFabricW` | F16 | D | domain_candidate |
| `AddTextureToPatterns` | F17 | R | domain_candidate |
| `AssignFabricToPattern` | F16 | D | domain_candidate |
| `AutoGenerateFabricDisplacementMap` | F17 | R | domain_candidate |
| `AutoGenerateFabricNormalMap` | F17 | R | domain_candidate |
| `AutoGenerateFabricOpacityMap` | F17 | R | domain_candidate |
| `AutoGenerateFabricRoughnessMap` | F17 | R | domain_candidate |
| `CombineZfab` | F16 | D | domain_candidate |
| `CreateZfabFromTextures` | F17 | D | domain_candidate |
| `DeleteFabric` | F16 | D | domain_candidate |
| `DeleteFabricDisplacementMap` | F17 | R | domain_candidate |
| `DeleteFabricNormalMap` | F17 | R | domain_candidate |
| `DeleteFabricOpacityMap` | F17 | R | domain_candidate |
| `DeleteFabricRoughnessMap` | F17 | R | domain_candidate |
| `ExportFabric` | F28 | D | domain_candidate |
| `ExportFabricW` | F28 | D | domain_candidate |
| `ExportZFab` | F28 | D | domain_candidate |
| `ExportZFabW` | F28 | D | domain_candidate |
| `GetAPIMetaDataFromFile` | F35 | D | domain_candidate |
| `GetAPIMetaDataFromFileW` | F35 | D | domain_candidate |
| `GetBaseTextureMapImageFilePath` | F17 | D | domain_candidate |
| `GetBaseTextureMapImageFilePathW` | F17 | D | domain_candidate |
| `GetCurrentFabricIndex` | F16 | D | domain_candidate |
| `GetDisplacementMapImageFilePath` | F17 | D | domain_candidate |
| `GetDisplacementMapImageFilePathW` | F17 | D | domain_candidate |
| `GetFabricCount` | F16 | D | domain_candidate |
| `GetFabricIndex` | F16 | D | domain_candidate |
| `GetFabricIndexForPattern` | F16 | D | domain_candidate |
| `GetFabricIndexW` | F16 | D | domain_candidate |
| `GetFabricInfo` | F16 | D | domain_candidate |
| `GetFabricInfoW` | F16 | D | domain_candidate |
| `GetFabricInformation` | F16 | D | domain_candidate |
| `GetFabricInformationW` | F16 | D | domain_candidate |
| `GetFabricItemNo` | F35 | R | domain_candidate |
| `GetFabricItemNoW` | F35 | R | domain_candidate |
| `GetFabricLength` | F16 | D | domain_candidate |
| `GetFabricName` | F16 | D | domain_candidate |
| `GetFabricNameW` | F16 | D | domain_candidate |
| `GetFabricPBRMaterialBaseColor` | F17 | D | domain_candidate |
| `GetFabricStyleNameList` | F16 | D | domain_candidate |
| `GetFabricTextureMappingType` | F17 | D | domain_candidate |
| `GetFirstFabricTextureName` | F17 | D | domain_candidate |
| `GetFirstFabricTextureNameW` | F17 | D | domain_candidate |
| `GetMaterialType` | F17 | D | domain_candidate |
| `GetMetalness` | F17 | D | domain_candidate |
| `GetMetalnessMapImageFilePath` | F17 | D | domain_candidate |
| `GetMetalnessMapImageFilePathW` | F17 | D | domain_candidate |
| `GetNormalMapImageFilePath` | F17 | D | domain_candidate |
| `GetNormalMapImageFilePathW` | F17 | D | domain_candidate |
| `GetNormalMapIntensity` | F17 | D | domain_candidate |
| `GetOpacityIntensity` | F17 | D | domain_candidate |
| `GetOpacityMapImageFilePath` | F17 | D | domain_candidate |
| `GetOpacityMapImageFilePathW` | F17 | D | domain_candidate |
| `GetPBRMaterialDisplacementMapValue` | F17 | D | domain_candidate |
| `GetPrimaryFabric` | F16 | D | domain_candidate |
| `GetReflectionIntensity` | F17 | D | domain_candidate |
| `GetReflectionRoughness` | F17 | D | domain_candidate |
| `GetRoughnessMapImageFilePath` | F17 | D | domain_candidate |
| `GetRoughnessMapImageFilePathW` | F17 | D | domain_candidate |
| `GetRoughnessType` | F17 | D | domain_candidate |
| `GetRoughnessValueIntensity` | F17 | D | domain_candidate |
| `GetRoughnessValueMapIntensity` | F17 | D | domain_candidate |
| `GetUseSameColorAsFront` | F17 | D | domain_candidate |
| `GetUseSameMaterialAsFront` | F17 | D | domain_candidate |
| `ImportSubstanceFile` | F17 | D | domain_candidate |
| `ImportSubstanceFileAsFaceType` | F17 | D | domain_candidate |
| `ImportSubstanceFileAsFaceTypeW` | F17 | D | domain_candidate |
| `ImportSubstanceFileW` | F17 | D | domain_candidate |
| `IsRoughnessValueMapInvert` | F17 | D | domain_candidate |
| `ReplaceFabric` | F16 | D | domain_candidate |
| `SetBaseTextureMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetBaseTextureMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetCurrentFabricIndex` | F16 | D | domain_candidate |
| `SetCustomImage` | F17 | D | domain_candidate |
| `SetCustomImageW` | F17 | D | domain_candidate |
| `SetDisplacementMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetDisplacementMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetFabricInformation` | F16 | D | domain_candidate |
| `SetFabricInformationW` | F16 | D | domain_candidate |
| `SetFabricItemNo` | F35 | R | domain_candidate |
| `SetFabricItemNoW` | F35 | R | domain_candidate |
| `SetFabricName` | F16 | D | domain_candidate |
| `SetFabricNameW` | F16 | D | domain_candidate |
| `SetFabricPBRMaterialBaseColor` | F17 | D | domain_candidate |
| `SetMaterialType` | F17 | D | domain_candidate |
| `SetMetalness` | F17 | D | domain_candidate |
| `SetMetalnessMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetMetalnessMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetNormalMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetNormalMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetNormalMapIntensity` | F17 | D | domain_candidate |
| `SetOpacityIntensity` | F17 | D | domain_candidate |
| `SetOpacityMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetOpacityMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetPBRMaterialDisplacementMap` | F17 | D | domain_candidate |
| `SetPBRMaterialDisplacementMapValue` | F17 | D | domain_candidate |
| `SetReflectionIntensity` | F17 | D | domain_candidate |
| `SetReflectionRoughness` | F17 | D | domain_candidate |
| `SetRoughnessMapImageGivenFilePath` | F17 | D | domain_candidate |
| `SetRoughnessMapImageGivenFilePathW` | F17 | D | domain_candidate |
| `SetRoughnessType` | F17 | D | domain_candidate |
| `SetRoughnessValueIntensity` | F17 | D | domain_candidate |
| `SetRoughnessValueMapIntensity` | F17 | D | domain_candidate |
| `SetRoughnessValueMapInvert` | F17 | D | domain_candidate |
| `SetSubstancePreset` | F17 | D | domain_candidate |
| `SetSubstanceResolution` | F17 | D | domain_candidate |
| `SetTextureMapping` | F17 | D | domain_candidate |
| `SetUseSameColorAsFront` | F17 | D | domain_candidate |
| `SetUseSameMaterialAsFront` | F17 | D | domain_candidate |
| `TransformAOPOnFabric` | F17 | R | domain_candidate |
| `~FabricAPIInterface` | F30 | R | binding_internal_do_not_expose |

## utility_api (306)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `ABPNetworkAuth` | F30 | D | account_context_restricted |
| `AddBlockTypeToStyle` | F29 | D | domain_candidate |
| `AddColorSwatch` | F34 | D | domain_candidate |
| `AddColorSwatchW` | F34 | D | domain_candidate |
| `AddGraphicStyleFromImageFile` | F18 | R | domain_candidate |
| `AddGraphicStyleToPattern` | F18 | D | domain_candidate |
| `AddGraphicStyleToPatternV2` | F18 | R | domain_candidate |
| `AddLibraryColorSwatchList` | F34 | D | domain_candidate |
| `AddLineToCategory` | F29 | D | domain_candidate |
| `AddPinsForFabricValidation` | F12 | D | domain_candidate |
| `AddStyleToCategory` | F29 | D | domain_candidate |
| `AddUserCustomLibraryFolder` | F29 | R | domain_candidate |
| `AddUserCustomLibraryFolderW` | F29 | R | domain_candidate |
| `AlignAvatarsAndGarmentToCenter` | F07 | D | domain_candidate |
| `AutoGenerateGraphicDisplacementMap` | F18 | R | domain_candidate |
| `AutoGenerateGraphicNormalMap` | F18 | R | domain_candidate |
| `AutoGenerateGraphicOpacityMap` | F18 | R | domain_candidate |
| `AutoGenerateGraphicRoughnessMap` | F18 | R | domain_candidate |
| `AutoHang` | F09 | D | domain_candidate |
| `BakeUVTexture` | F25 | D | domain_candidate |
| `BakeUVTextureW` | F25 | D | domain_candidate |
| `ChangeMetaDataValueForCurrentGarment` | F35 | D | domain_candidate |
| `CheckZPRJForUnsavedChanges` | F01 | D | domain_candidate |
| `CleanFilePath` | F30 | R | adapter_helper_candidate |
| `ConvertTrimsToButtons` | F21 | R | domain_candidate |
| `CopyFromFirstClothCache` | F26 | D | domain_candidate |
| `CopyGraphicStyle` | F18 | R | domain_candidate |
| `CreateButtonholesForButtonHeads` | F21 | R | domain_candidate |
| `CreateProgressBar` | F30 | D | adapter_helper_candidate |
| `CreateUserCustomLibrary` | F29 | R | domain_candidate |
| `CurrentlyThemeInCLO` | F30 | D | adapter_helper_candidate |
| `DeleteAvatar` | F14 | D | domain_candidate |
| `DeleteColorSwatchLibraryTabByName` | F34 | D | domain_candidate |
| `DeleteColorSwatchListItem` | F34 | D | domain_candidate |
| `DeleteGraphicDisplacementMap` | F18 | R | domain_candidate |
| `DeleteGraphicNormalMap` | F18 | R | domain_candidate |
| `DeleteGraphicOpacityMap` | F18 | R | domain_candidate |
| `DeleteGraphicRoughnessMap` | F18 | R | domain_candidate |
| `DeleteProgressBar` | F30 | D | adapter_helper_candidate |
| `DeleteUserCustomLibrary` | F29 | R | domain_candidate |
| `DeleteUserCustomLibraryFolder` | F29 | R | domain_candidate |
| `DeleteWidgets` | F30 | D | adapter_helper_candidate |
| `DisplayMessageBox` | F30 | D | adapter_helper_candidate |
| `DisplayMessageBoxW` | F30 | D | adapter_helper_candidate |
| `DrawInternalLinesAroundGraphic` | F18 | R | domain_candidate |
| `FastenButtons` | F21 | R | domain_candidate |
| `FitAllUV` | F25 | D | domain_candidate |
| `GenerateZippersFromObj` | F22 | R | domain_candidate |
| `Get3DGarmentRenderingStyle` | F27 | D | domain_candidate |
| `GetAPIMetaData` | F35 | D | domain_candidate |
| `GetAPIMetaDataW` | F35 | D | domain_candidate |
| `GetActiveWorkspaceFileName` | F30 | R | adapter_helper_candidate |
| `GetActiveWorkspaceFileNameW` | F30 | R | adapter_helper_candidate |
| `GetAnimationLayerFrameRange` | F26 | D | domain_candidate |
| `GetAssetShareRoot` | F29 | R | domain_candidate |
| `GetAvatarMeasurements` | F15 | R | domain_candidate |
| `GetAvatarOpacityMaps` | F14 | D | domain_candidate |
| `GetAvatarProperties` | F14 | D | domain_candidate |
| `GetAvatarSoftBodyStiffness` | F14 | D | domain_candidate |
| `GetAvatarSubdivisionLevel` | F14 | D | domain_candidate |
| `GetAvatarTexureMap` | F14 | D | domain_candidate |
| `GetBasePath` | F30 | R | domain_candidate |
| `GetButtonHeadStyleColor` | F21 | D | domain_candidate |
| `GetButtonHeadStyleListWithIndex` | F21 | R | domain_candidate |
| `GetButtonHoleStyleColor` | F21 | D | domain_candidate |
| `GetButtonPairInfoAsJson` | F21 | R | domain_candidate |
| `GetClothPositions` | F02 | D | domain_candidate |
| `GetColorSwatchLibraryTabList` | F34 | D | domain_candidate |
| `GetColorSwatchLibraryTabListW` | F34 | D | domain_candidate |
| `GetCurrentAnimationFrame` | F26 | D | domain_candidate |
| `GetCustomViewInformation` | F27 | D | domain_candidate |
| `GetCustomViewInformationW` | F27 | D | domain_candidate |
| `GetEndAnimationFrame` | F26 | D | domain_candidate |
| `GetGraphicDisplacementMapTexture` | F18 | D | domain_candidate |
| `GetGraphicMetalnessMapTexture` | F18 | D | domain_candidate |
| `GetGraphicNormalMapTexture` | F18 | D | domain_candidate |
| `GetGraphicOpacityMapTexture` | F18 | D | domain_candidate |
| `GetGraphicRoughnessMapTexture` | F18 | D | domain_candidate |
| `GetGraphicStyleColor` | F18 | D | domain_candidate |
| `GetGraphicStyleCount` | F18 | D | domain_candidate |
| `GetGraphicStyleDimensions` | F18 | D | domain_candidate |
| `GetGraphicStyleDimensionsOnPattern` | F18 | R | domain_candidate |
| `GetGraphicStyleListWithIndex` | F18 | R | domain_candidate |
| `GetGraphicStyleName` | F18 | D | domain_candidate |
| `GetGraphicStylePatternPieceIndices` | F18 | R | domain_candidate |
| `GetGraphicStylePlacementPoints` | F18 | R | domain_candidate |
| `GetGraphicStylePosition` | F18 | D | domain_candidate |
| `GetInternalShapeInformation` | F02 | R | domain_candidate |
| `GetIntersectionPoints` | F02 | R | domain_candidate |
| `GetMajorVersion` | F30 | D | domain_candidate |
| `GetMaterialProperties` | F17 | R | domain_candidate |
| `GetMaterialPropertiesAsJson` | F17 | R | domain_candidate |
| `GetMaterialTextureTransformations` | F17 | R | domain_candidate |
| `GetMetaDataForCurrentGarment` | F35 | D | domain_candidate |
| `GetMetaDataForCurrentGarmentW` | F35 | D | domain_candidate |
| `GetMinorVersion` | F30 | D | domain_candidate |
| `GetNormalBlendingMethod` | F25 | D | domain_candidate |
| `GetObjectBrowserContext` | F02 | R | domain_candidate |
| `GetObjectBrowserItems` | F02 | R | domain_candidate |
| `GetPatchVersion` | F30 | D | domain_candidate |
| `GetPatternSnapShotImageOption` | F03 | D | domain_candidate |
| `GetPatternSnapShotInformationOption` | F03 | D | domain_candidate |
| `GetPatternSnapShotLineOption` | F03 | D | domain_candidate |
| `GetPatternSnapShotSizeOption` | F03 | D | domain_candidate |
| `GetProjectFilePath` | F01 | D | domain_candidate |
| `GetProjectFilePathW` | F01 | D | domain_candidate |
| `GetProjectName` | F01 | D | domain_candidate |
| `GetProjectNameW` | F01 | D | domain_candidate |
| `GetQualityRenderStatus` | F27 | D | domain_candidate |
| `GetRenderImageVideoProperties` | F27 | R | domain_candidate |
| `GetRenderingProperties` | F27 | R | domain_candidate |
| `GetSchematicRender` | F27 | D | domain_candidate |
| `GetSimulationQuality` | F09 | D | domain_candidate |
| `GetStartAnimationFrame` | F26 | D | domain_candidate |
| `GetStyleSheetCodeForWidget` | F30 | D | adapter_helper_candidate |
| `GetStyleSheetCodeForWidgetW` | F30 | D | adapter_helper_candidate |
| `GetTopStitchColor` | F20 | D | domain_candidate |
| `GetTopStitchCount` | F20 | D | domain_candidate |
| `GetTopStitchDistanceValue` | F20 | R | domain_candidate |
| `GetTopStitchIndex` | F20 | D | domain_candidate |
| `GetTopStitchName` | F20 | D | domain_candidate |
| `GetTopStitchNumberOfLines` | F20 | R | domain_candidate |
| `GetTopStitchOffsetIndex` | F20 | R | domain_candidate |
| `GetTopStitchOffsetValue` | F20 | R | domain_candidate |
| `GetTopStitchOpacity` | F20 | D | domain_candidate |
| `GetTopStitchWidthValue` | F20 | R | domain_candidate |
| `GetTotalEndAnimationFrame` | F26 | D | domain_candidate |
| `GetTotalGraphicItemQuantity` | F18 | D | domain_candidate |
| `GetTrimMaterialProperties` | F19 | D | domain_candidate |
| `GetTrimStyleColor` | F19 | D | domain_candidate |
| `GetTrimStyleCount` | F19 | D | domain_candidate |
| `GetTrimStyleIndex` | F19 | D | domain_candidate |
| `GetTrimStyleListWithIndex` | F19 | R | domain_candidate |
| `GetTrimStyleName` | F19 | D | domain_candidate |
| `GetUserHeadQuarterId` | F30 | D | account_context_restricted |
| `GetUserHeadQuarterIdW` | F30 | D | account_context_restricted |
| `GetViewPoint` | F27 | D | domain_candidate |
| `GetWindActive` | F26 | R | domain_candidate |
| `GetWindControllerSettings` | F26 | D | domain_candidate |
| `GetWindPosition` | F26 | R | domain_candidate |
| `GetWindRotation` | F26 | R | domain_candidate |
| `GetZipperStyleAssetType` | F22 | D | domain_candidate |
| `GetZipperStyleFunctionType` | F22 | D | domain_candidate |
| `GetZipperStyleName` | F22 | D | domain_candidate |
| `GetZipperStyleTapeThickness` | F22 | D | domain_candidate |
| `GetZipperStyleTeethType` | F22 | D | domain_candidate |
| `GetZipperStyleTeethWidth` | F22 | D | domain_candidate |
| `GetZipperStyleWeight` | F22 | D | domain_candidate |
| `IsGraphicInstanceLocked` | F18 | R | domain_candidate |
| `IsGraphicStyleLocked` | F18 | R | domain_candidate |
| `IsReadableImageFormat` | F30 | D | adapter_helper_candidate |
| `IsReadableImageFormatW` | F30 | D | adapter_helper_candidate |
| `IsShowAvatar` | F14 | D | domain_candidate |
| `LoadCustomViewIn3DWindow` | F27 | D | domain_candidate |
| `LoadLibraryColorSwatchList` | F34 | D | domain_candidate |
| `MoveAnimationFrame` | F26 | D | domain_candidate |
| `NewProject` | F01 | D | domain_candidate |
| `OpenButtonHeadStyleFileByIndex` | F21 | R | domain_candidate |
| `OpenGraphicStyleFileByIndex` | F18 | R | domain_candidate |
| `OpenTrimStyleFileByIndex` | F19 | R | domain_candidate |
| `PlaceGraphicOnInternalShape` | F18 | R | domain_candidate |
| `PlaceTopstitchOnInternalLine` | F20 | R | domain_candidate |
| `ReDrape3DArrangement` | F07 | R | domain_candidate |
| `Refresh3DWindow` | F30 | D | adapter_helper_candidate |
| `RegisterPythonScript` | F30 | R | adapter_helper_candidate |
| `RegisterPythonScriptFolder` | F30 | R | adapter_helper_candidate |
| `RegisterPythonScriptFolderW` | F30 | R | adapter_helper_candidate |
| `RegisterPythonScriptW` | F30 | R | adapter_helper_candidate |
| `RegisterWidget` | F30 | D | adapter_helper_candidate |
| `RemoveGraphicStyle` | F18 | R | domain_candidate |
| `ReplaceGraphicStyleFromImage` | F18 | D | domain_candidate |
| `ReplaceGraphicStyleFromImageW` | F18 | R | domain_candidate |
| `RepositionGraphicByAnchor` | F18 | R | domain_candidate |
| `ResetClothArrangement` | F07 | D | domain_candidate |
| `ResetUVTo2DArrangement` | F25 | D | domain_candidate |
| `ResetWidgetRegistry` | F30 | D | adapter_helper_candidate |
| `RunAnimationRecording` | F26 | D | domain_candidate |
| `SaveCLOFileThumbnail` | F01 | D | domain_candidate |
| `Set3DGarmentRenderingStyle` | F27 | D | domain_candidate |
| `Set3DWindowTitle` | F30 | D | adapter_helper_candidate |
| `Set3DWindowTitleW` | F30 | D | adapter_helper_candidate |
| `SetAPF` | F07 | D | domain_candidate |
| `SetAPIMetaData` | F35 | D | domain_candidate |
| `SetAPIMetaDataW` | F35 | D | domain_candidate |
| `SetAnimationRecording` | F26 | D | domain_candidate |
| `SetAssetShareRoot` | F29 | R | domain_candidate |
| `SetAvatarActivation` | F14 | D | domain_candidate |
| `SetAvatarMeshTexture` | F14 | D | domain_candidate |
| `SetAvatarOpacityMap` | F14 | D | domain_candidate |
| `SetAvatarOpacityMapByIndex` | F14 | D | domain_candidate |
| `SetAvatarProperties` | F14 | D | domain_candidate |
| `SetAvatarSmooth` | F14 | D | domain_candidate |
| `SetAvatarSoftBodyStiffness` | F14 | D | domain_candidate |
| `SetAvatarTexureMap` | F14 | D | domain_candidate |
| `SetBasePath` | F30 | R | domain_candidate |
| `SetBaseTextureMapImageDesaturation` | F17 | R | domain_candidate |
| `SetButtonHeadStyleColor` | F21 | D | domain_candidate |
| `SetButtonHoleStyleColor` | F21 | D | domain_candidate |
| `SetCamViewPoint` | F27 | D | domain_candidate |
| `SetColorSwatchLibraryTabName` | F34 | D | domain_candidate |
| `SetColorSwatchListItemName` | F34 | D | domain_candidate |
| `SetCropBackground` | F27 | D | domain_candidate |
| `SetCurrentAnimationFrame` | F26 | D | domain_candidate |
| `SetEndAnimationFrame` | F26 | D | domain_candidate |
| `SetEnvironmentDisplayProperties` | F27 | D | domain_candidate |
| `SetFormat3DBackground` | F27 | D | domain_candidate |
| `SetGarmentDisplayProperties` | F27 | D | domain_candidate |
| `SetGraphicBaseColorMapTexture` | F18 | D | domain_candidate |
| `SetGraphicDisplacementMapTexture` | F18 | D | domain_candidate |
| `SetGraphicInstanceLocked` | F18 | R | domain_candidate |
| `SetGraphicMetalnessMapTexture` | F18 | D | domain_candidate |
| `SetGraphicNormalMapTexture` | F18 | D | domain_candidate |
| `SetGraphicOpacityMapTexture` | F18 | D | domain_candidate |
| `SetGraphicRoughnessMapTexture` | F18 | D | domain_candidate |
| `SetGraphicStyleBaseColorMapTextureDesaturation` | F18 | R | domain_candidate |
| `SetGraphicStyleColor` | F18 | D | domain_candidate |
| `SetGraphicStyleDimensions` | F18 | D | domain_candidate |
| `SetGraphicStyleDimensionsOnPattern` | F18 | R | domain_candidate |
| `SetGraphicStyleHeight` | F18 | D | domain_candidate |
| `SetGraphicStyleLocked` | F18 | R | domain_candidate |
| `SetGraphicStyleName` | F18 | D | domain_candidate |
| `SetGraphicStylePositionOnPattern` | F18 | R | domain_candidate |
| `SetGraphicStyleToGraphic` | F18 | D | domain_candidate |
| `SetGraphicStyleWidth` | F18 | D | domain_candidate |
| `SetMaterialProperties` | F17 | R | domain_candidate |
| `SetMaterialTextureTransformations` | F17 | R | domain_candidate |
| `SetMetaDataForCurrentGarment` | F35 | D | domain_candidate |
| `SetNormalBlendingMethod` | F25 | D | domain_candidate |
| `SetObjectBrowserContext` | F02 | R | domain_candidate |
| `SetPatternSnapShotImageOption` | F03 | D | domain_candidate |
| `SetPatternSnapShotInformationOption` | F03 | D | domain_candidate |
| `SetPatternSnapShotLineOption` | F03 | D | domain_candidate |
| `SetPatternSnapShotSizeOption` | F03 | D | domain_candidate |
| `SetProgress` | F30 | D | adapter_helper_candidate |
| `SetProgressW` | F30 | D | adapter_helper_candidate |
| `SetQualityRender` | F27 | D | domain_candidate |
| `SetRenderImageVideoProperties` | F27 | R | domain_candidate |
| `SetRenderingProperties` | F27 | R | domain_candidate |
| `SetSchematicBrightness` | F27 | D | domain_candidate |
| `SetSchematicClothColor` | F27 | D | domain_candidate |
| `SetSchematicClothRenderType` | F27 | D | domain_candidate |
| `SetSchematicInternalLineWidth` | F27 | D | domain_candidate |
| `SetSchematicRender` | F27 | D | domain_candidate |
| `SetSchematicSeamLineWidth` | F27 | D | domain_candidate |
| `SetSchematicSilhouetteLineWidth` | F27 | D | domain_candidate |
| `SetSchematicTopstitchLineScalePercent` | F27 | D | domain_candidate |
| `SetShowHideAvatar` | F14 | D | domain_candidate |
| `SetShowHideColorOptions` | F27 | D | domain_candidate |
| `SetShowSchematicInternalLine` | F27 | D | domain_candidate |
| `SetShowSchematicSeamLine` | F27 | D | domain_candidate |
| `SetShowSchematicSilhouetteLine` | F27 | D | domain_candidate |
| `SetShowSchematicTopstitchLine` | F27 | D | domain_candidate |
| `SetSimulationAirDamping` | F09 | D | domain_candidate |
| `SetSimulationCGFinishCondition` | F09 | D | domain_candidate |
| `SetSimulationCGIterationCount` | F09 | D | domain_candidate |
| `SetSimulationCGResidual` | F09 | D | domain_candidate |
| `SetSimulationGravity` | F09 | D | domain_candidate |
| `SetSimulationGroundCollision` | F09 | D | domain_candidate |
| `SetSimulationGroundHeight` | F09 | D | domain_candidate |
| `SetSimulationLayerBasedCollisionDetection` | F09 | D | domain_candidate |
| `SetSimulationNonlinearSimulation` | F09 | D | domain_candidate |
| `SetSimulationNumberOfCPUInUse` | F09 | D | domain_candidate |
| `SetSimulationNumberOfSimulation` | F09 | D | domain_candidate |
| `SetSimulationQuality` | F09 | D | domain_candidate |
| `SetSimulationSelfCollisionAvoidanceStiffness` | F09 | D | domain_candidate |
| `SetSimulationSelfCollisionIterationCount` | F09 | D | domain_candidate |
| `SetSimulationTimeStep` | F09 | D | domain_candidate |
| `SetStartAnimationFrame` | F26 | D | domain_candidate |
| `SetTopStitchColor` | F20 | D | domain_candidate |
| `SetTopStitchDistanceValue` | F20 | R | domain_candidate |
| `SetTopStitchName` | F20 | R | domain_candidate |
| `SetTopStitchNumberOfLines` | F20 | R | domain_candidate |
| `SetTopStitchOffsetIndex` | F20 | R | domain_candidate |
| `SetTopStitchOpacity` | F20 | D | domain_candidate |
| `SetTopStitchWidthValue` | F20 | R | domain_candidate |
| `SetTrimDisplaySettings` | F19 | D | domain_candidate |
| `SetTrimMaterialProperties` | F19 | D | domain_candidate |
| `SetTrimStyleColor` | F19 | D | domain_candidate |
| `SetViewControlDefaults` | F30 | D | domain_candidate |
| `SetViewPoint` | F27 | D | domain_candidate |
| `SetWindActive` | F26 | R | domain_candidate |
| `SetWindControllerSettings` | F26 | D | domain_candidate |
| `SetWindPosition` | F26 | R | domain_candidate |
| `SetWindRotation` | F26 | R | domain_candidate |
| `SetZipperBottomStopperStyle` | F22 | D | domain_candidate |
| `SetZipperPullerStyle` | F22 | D | domain_candidate |
| `SetZipperSliderStyle` | F22 | D | domain_candidate |
| `SetZipperStyleAssetType` | F22 | D | domain_candidate |
| `SetZipperStyleFunctionType` | F22 | D | domain_candidate |
| `SetZipperStyleName` | F22 | D | domain_candidate |
| `SetZipperStyleTapeThickness` | F22 | D | domain_candidate |
| `SetZipperStyleTeethType` | F22 | D | domain_candidate |
| `SetZipperStyleTeethWidth` | F22 | D | domain_candidate |
| `SetZipperStyleWeight` | F22 | D | domain_candidate |
| `SetZipperTopStopperStyle` | F22 | D | domain_candidate |
| `SetZoomView` | F27 | D | domain_candidate |
| `Simulate` | F09 | D | domain_candidate |
| `UVPacking` | F25 | D | domain_candidate |
| `UnfastenAllButtons` | F21 | R | domain_candidate |
| `UnlinkGraphicStyleAllColorways` | F34 | R | conditional_authoring_candidate |
| `UpdateCloStyleForPlugIn` | F30 | D | adapter_helper_candidate |
| `UpdatePropertyWindow` | F30 | D | adapter_helper_candidate |
| `ValidateCLOFile` | F01 | R | adapter_helper_candidate |
| `ValidateCLOFileW` | F01 | R | adapter_helper_candidate |
| `stringToMD5` | F30 | D | adapter_helper_candidate |
| `toUtf8` | F30 | D | adapter_helper_candidate |

## rest_api (3)

| Symbol | Familie | Beleg | Geplante Rolle |
|---|---|---|---|
| `CallRESTPut` | F30 | D | integration_helper_restricted |
| `CallbackRestMultiRequest` | F30 | D | integration_helper_restricted |
| `CallbackRestRequest` | F30 | D | integration_helper_restricted |

## Options-/Datentypen und Konstanten

65 Klassen/Enums, 67 auf Modulebene sichtbare Enum-Aliase; 549 öffentliche Klassenmember. `name`/`value`, Methoden und Enumwerte sind mitgezählt und nicht 549 einstellbare Properties. Gemeinsame CLO-Typen beweisen keinen erreichbaren MD-Endpunkt.

### ApiTypes.AlembicUnit

Familien: F28. Member: `MEASURE_UNIT_8_6_FEET`, `MEASURE_UNIT_8_FEET`, `MEASURE_UNIT_AUTO`, `MEASURE_UNIT_CM`, `MEASURE_UNIT_FEET`, `MEASURE_UNIT_INCH`, `MEASURE_UNIT_M`, `MEASURE_UNIT_MM`.

### ApiTypes.AttachFileInfo

Familien: F30. Member: `fileName`, `filePath`.

### ApiTypes.ButtonPairEdgeOrigin

Familien: F02. Member: `BUTTON_PAIR_EDGE_ORIGIN_BOTTOM`, `BUTTON_PAIR_EDGE_ORIGIN_TOP`, `name`, `value`.

### ApiTypes.ButtonPairPlacementOption

Familien: F02. Member: `buttonAngleDegree`, `buttonHeadStyleIndex`, `buttonholeAngleDegree`, `buttonholeHeight`, `buttonholeStyleIndex`, `buttonholeWidth`, `edgeOrigin`.

### ApiTypes.CleanedPathResult

Familien: F30. Member: `detected_type`, `http_safe_filename`, `isolated_filename`, `universal_clean_path`, `windows_long_path_variant`, `windows_native_path`.

### ApiTypes.CloApiAnchorPoint

Familien: F18. Member: `CLOAPI_ANCHOR_CENTER`, `CLOAPI_ANCHOR_DOWN`, `CLOAPI_ANCHOR_LEFT`, `CLOAPI_ANCHOR_LEFT_DOWN`, `CLOAPI_ANCHOR_LEFT_UP`, `CLOAPI_ANCHOR_RIGHT`, `CLOAPI_ANCHOR_RIGHT_DOWN`, `CLOAPI_ANCHOR_RIGHT_UP`, `CLOAPI_ANCHOR_UP`, `name`, `value`.

### ApiTypes.CloApiAvatarMeasurement

Familien: F15. Member: `basicLength`, `measurementName`, `measurementType`, `surfaceLength`, `unit`, `value`.

### ApiTypes.CloApiGraphicDimensions

Familien: F18. Member: `height`, `width`.

### ApiTypes.CloApiGraphicPlacementPoints

Familien: F18. Member: `center`, `corners`, `edgeCenters`.

### ApiTypes.CloApiGraphicPosition

Familien: F18. Member: `x`, `y`.

### ApiTypes.CloApiInternalShape

Familien: F02. Member: `intersections`, `lines`, `name`.

### ApiTypes.CloApiIntersectionPoint

Familien: F02. Member: `coordinate`, `lineANumber`, `lineBNumber`.

### ApiTypes.CloApiLine

Familien: F02. Member: `end`, `lineNumber`, `start`.

### ApiTypes.CloApiPoint

Familien: F02. Member: `x`, `y`.

### ApiTypes.CloApiRestRequest

Familien: F30. Member: `attachements`, `formData`, `header`, `method`, `payload`, `url`.

### ApiTypes.CloApiRestResponse

Familien: F30. Member: `buffer`, `header`, `responseCode`.

### ApiTypes.CloApiRgb

Familien: F17. Member: `B`, `G`, `R`.

### ApiTypes.CloApiRgba

Familien: F17. Member: `A`, `B`, `G`, `R`.

### ApiTypes.CloGroundData

Familien: F09. Member: `avg_pos`, `b`, `g`, `index`, `r`, `y`.

### ApiTypes.ExportDxfOption

Familien: F28, F35. Member: `m_ExportBBType`, `m_ExportDXFFormatType`, `m_RotateAngle`, `m_bCheckedConvertCtoS`, `m_bDuplicateNotch`, `m_bExportSelectedPatterns`, `m_bExportWithoutBaselines`, `m_bExportWithoutGrading`, `m_bMetric`, `m_bOptimizeCurvePoints`, `m_fScale`.

### ApiTypes.ExportTechPackType

Familien: F28, F35. Member: `CLO_API_TECH_PACK`, `CLO_DUMMY`, `CLO_SET_SREST`, `CLO_SET_TECH_PACK`, `CLO_TECH_PACK`, `name`, `value`.

### ApiTypes.ExportTechpackOption

Familien: F28, F35. Member: `m_AuthenticationKeyForAPI`, `m_ExportType`, `m_ShowBaseLineFor3DCapturePerColorway`, `m_bCaptureHighResolutionFrontThumbnail`, `m_bCaptureItemThumbnail`, `m_bCapturePatternLayoutThumbnail`, `m_bCapturePatternLayoutThumbnailForCloset2DPatternWindow`, `m_bCapturePatternLayoutThumbnailWithFabricMark`, `m_bCapturePatternLayoutThumbnailWithTrimMark`, `m_bCaptureSceneThumbnailWithAvatar`, `m_bCaptureSceneThumbnailWithMark`, `m_bCaptureSceneThumbnailWithoutAvatar`, `m_bCaptureTurntableThumbnail`, `m_bExportTextures`, `m_bSaveZpac`, `m_bSaveZprj`, `m_bShowModalProgressBar`, `m_bUseAverageColor`, `m_bUseCustomImageAsThumbnail`.

### ApiTypes.ExportUSDOption

Familien: F28. Member: `m_avatarPrimPath`, `m_bAssignAvatar`, `m_bAssignGarment`, `m_bAssignSceneNProp`, `m_bExportSimulationData`, `m_bExportStrandData`, `m_garmentPrimPath`, `m_metersPerUnit`, `m_sceneNPropPrimPath`, `m_upAxis`.

### ApiTypes.GraphicRemoveMode

Familien: F18. Member: `GRAPHIC_REMOVE_BROWSER_ONLY`, `GRAPHIC_REMOVE_PATTERN_AND_BROWSER`, `GRAPHIC_REMOVE_PATTERN_ONLY`, `name`, `value`.

### ApiTypes.HI_RES_TOLERANCE_TYPE

Familien: F02. Member: `HI_RES_TOLERANCE_COLLISION_THICKNESS`, `HI_RES_TOLERANCE_PARTICLE_DISTANCE`, `HI_RES_TOLERANCE_SKIN_OFFSET`, `name`, `value`.

### ApiTypes.ImportAlembicOption

Familien: F28. Member: `aLoadType`, `aScale`, `aUnit`, `boolAddArrangementPoints`, `boolAlignBottonToGround`, `boolAutoCreateFittingSuit`, `boolMoveGarmentToStartPosition`, `boolTrace2DPatternsFromUVMap`, `morphingFrameCount`, `translationValueX`, `translationValueY`, `translationValueZ`.

### ApiTypes.ImportDxfOption

Familien: F28, F35. Member: `m_Angle`, `m_Scale`, `m_SwapCuttingLineAndSewingLine`, `m_bAppend`, `m_bAutoDistribute`, `m_bAutoScale`, `m_bAutoTraceAsInternalLines`, `m_bConvertToSeamAllowance`, `m_bImportAllDrawCurvePoint`, `m_bImportNotchTo`, `m_bImportPatternAnnotation`, `m_bIncludeNotchs`, `m_bOptimizeAllCurvePoints`, `m_bRemoveNonGradingPoints`, `m_eNotchImportPlacement`.

### ApiTypes.ImportExportOption

Familien: F28. Member: `ImportObjectType`, `axisX`, `axisY`, `axisZ`, `bAdd`, `bAddArrangementPoints`, `bAutoCreateFittingSuit`, `bAutoTranslate`, `bAvatarUnifiedUVCoordinates`, `bClothUnifiedUVCoordinates`, `bCreateAvatarBlendShapeAnimation`, `bCreateAvatarCacheAnimation`, `bCreateAvatarJointAnimation`, `bCreateCamera`, `bCreateClothCacheAnimation`, `bCreateMetallicRoughnessMap`, `bCreateUnifiedTexture`, `bDiffuseColorCombined`, `bEmbedded`, `bExcludeAmbient`, `bExportAvatar`, `bExportFabric`, `bExportGarment`, `bExportLight`, `bIncludeAvatarShape`, `bIncludeHiddenObject`, `bIncludeInnerShape`, `bInvertX`, `bInvertY`, `bInvertZ`, `bMetaData`, `bMoveGarment`, `bOpacityMap`, `bSaveColorWays`, `bSaveColorWaysSingleFile`, `bSaveInZip`, `bSingleObject`, `bSizeAndPoseFromAvatar`, `bThin`, `bTrace2DPatternsUVMap`, `bUnifiedDiffuseMap`, `bUnifiedDisplacementMap`, `bUnifiedMetalnessMap`, `bUnifiedNormalMap`, `bUnifiedOpacityMap`, `bUnifiedRoughnessMap`, `bUnifiedUVCoordinates`, `bUseInifinteSeams`, `buttonList`, `fbxSdkVersion`, `graphicList`, `m_AuthenticationKeyForAPI`, `patternList`, `scale`, `translationValueX`, `translationValueY`, `translationValueZ`, `unifiedTextureBakeMargin`, `unifiedTextureBakeRelateive`, `unifiedTextureFillSeamSize`, `unifiedTextureSize`, `weldType`, `zipperList`.

### ApiTypes.ImportZPRJOption

Familien: F28. Member: `bAppend`, `bLoadAvatar`, `bLoadCustomView`, `bLoadDisplaySettings`, `bLoadGarment`, `bLoadRenderProperties`, `bLoadSceneAndProps`, `translationUnit`, `translationValueX`, `translationValueY`, `translationValueZ`.

### ApiTypes.MaterialBaseColorMapOptions

Familien: F17. Member: `desaturate_enabled`, `has_map`, `image_path`, `recolor_enabled`, `shadow_brightness`, `shadow_intensity`, `switch_enabled`, `transformation`.

### ApiTypes.MaterialBaseColorOptions

Familien: F17. Member: `color_hex_or_name`, `map`.

### ApiTypes.MaterialContextOptions

Familien: F17. Member: `materialType`, `printType`, `targetComponent`, `textureMappingType`.

### ApiTypes.MaterialDisplacementMapOptions

Familien: F17. Member: `amount_mm`, `clipping_mm`, `has_displacement_map`, `image_path`, `keep_continuity`, `particle_distance_mm`, `shift_mm`.

### ApiTypes.MaterialFaceOptions

Familien: F17. Member: `GetBaseColorMap`, `GetDisplacementMap`, `GetMetalnessMap`, `GetNormalMap`, `GetOpacityMap`, `GetPresentMaps`, `GetRoughnessMap`, `base_color`, `displacement_map`, `normal_map`, `opacity`, `reflection`, `texture_mapping`, `type`.

### ApiTypes.MaterialMapTransformationOptions

Familien: F17. Member: `angle`, `aspect_ratio_on`, `height_mm`, `height_percent`, `position_x_mm`, `position_y_mm`, `width_mm`, `width_percent`.

### ApiTypes.MaterialMetalnessMapOptions

Familien: F17. Member: `has_map`, `image_path`, `transformation`.

### ApiTypes.MaterialNormalMapOptions

Familien: F17. Member: `has_normal_map`, `image_path`, `intensity`, `transformation`.

### ApiTypes.MaterialOpacityMapOptions

Familien: F17. Member: `has_map`, `image_path`, `mode`, `transformation`.

### ApiTypes.MaterialOpacityOptions

Familien: F17. Member: `map`, `opacity_value`.

### ApiTypes.MaterialPropertyOptions

Familien: F17. Member: `GetBackFaceOptions`, `GetContext`, `GetFrontFaceOptions`, `GetSelectedFaceOptions`, `GetSideFaceOptions`, `back`, `contextOptions`, `front`, `material_type`, `physical_preset`, `physical_thickness_mm`, `physical_type`, `side`.

### ApiTypes.MaterialReflectionOptions

Familien: F17. Member: `metalness`, `metalness_map`, `reflection_intensity`, `roughness`.

### ApiTypes.MaterialRoughnessOptions

Familien: F17. Member: `has_map`, `image_path`, `invert`, `map_intensity`, `type`.

### ApiTypes.MaterialTargetComponent

Familien: F17. Member: `COMPONENT_BACK`, `COMPONENT_BUTTON`, `COMPONENT_FRONT`, `COMPONENT_NONE`, `COMPONENT_SIDE`, `COMPONENT_THREAD`, `name`, `value`.

### ApiTypes.MimeData

Familien: F30. Member: `mimeNmae`, `mimeType`, `mimeValue`.

### ApiTypes.OBJECT_BROWSER_CATEGORY

Familien: F02. Member: `OB_BUTTON`, `OB_BUTTONHOLE`, `OB_FABRIC`, `OB_GRAPHIC`, `OB_PUCKERING`, `OB_TOPSTITCH`, `OB_TRIM`, `OB_ZIPPER`, `name`, `value`.

### ApiTypes.ObjRegisterOptions

Familien: F22. Member: `addToObjectBrowser`, `axisX`, `axisY`, `axisZ`, `invertX`, `invertY`, `invertZ`, `objFilePath`, `objectType`, `pullerMeshNames`, `pullerPositionX`, `pullerPositionY`, `pullerPositionZ`, `scaleUnit`, `scaleValue`, `secondObjFilePath`, `sliderMeshNames`, `teethSpace`.

### ApiTypes.ObjectBrowserContextOptions

Familien: F02. Member: `bIncludePrints`, `bIncludeUnusedObjects`, `bShowAllColorways`, `colorwayIndex`, `folderName`, `showAllColorways`, `styleChipIndex`, `subItemIndex`, `targetPrint`, `type`.

### ApiTypes.ObjectBrowserResult

Familien: F02. Member: `message`, `objectUid`, `success`.

### ApiTypes.ObjectBrowserType

Familien: F02. Member: `OB_TYPE_AVATAR`, `OB_TYPE_BUTTON`, `OB_TYPE_BUTTON_HOLE`, `OB_TYPE_FABRIC`, `OB_TYPE_GRADING`, `OB_TYPE_GRAPHIC`, `OB_TYPE_PATTERN`, `OB_TYPE_POM`, `OB_TYPE_PUCKERING`, `OB_TYPE_TOPSTITCH`, `OB_TYPE_TRIM`, `OB_TYPE_ZIPPER`, `name`, `value`.

### ApiTypes.PatternSnapShotColorwayOption

Familien: F03, F34. Member: `ColorwayOption`, `m_customSelectColorwayIndexes`.

### ApiTypes.PatternSnapShotImageOption

Familien: F03, F34. Member: `FabricTextureOpacity`, `ShowFabricTexture`, `ShowGraphicTexture`, `ShowPatternTexture`.

### ApiTypes.PatternSnapShotInformationOption

Familien: F03, F34. Member: `ButtonHoleType`, `GradingSizeNameType`, `GrainLineType`, `LineLengthType`, `Measurement2DType`, `NestInformationType`, `PatternAnnotationType`, `PatternNameType`, `SeamTapingType`, `ShowButtonHole`, `ShowGradingSizeName`, `ShowGrainLine`, `ShowLineLength`, `ShowMeasurement2D`, `ShowNestInformation`, `ShowPatternAnnotation`, `ShowPatternName`, `ShowSeamTaping`.

### ApiTypes.PatternSnapShotLineOption

Familien: F03, F34. Member: `BaselineColor`, `BaselineType`, `GraphicOutlineColor`, `GraphicOutlineType`, `InternalLineColor`, `InternalLineType`, `NotchColor`, `NotchType`, `PatternOutLineType`, `PatternOutlineColor`, `ReferenceLineColor`, `ReferenceLineType`, `SeamAllowanceColor`, `SeamAllowanceType`, `ShowBaseline`, `ShowGraphicOutline`, `ShowInternalLine`, `ShowNotch`, `ShowPatternOutline`, `ShowReferenceLine`, `ShowSeamAllowance`, `ShowSymmetricInstanceLine`, `SymmetricInstanceLineColor`, `SymmetricInstanceLineType`.

### ApiTypes.PatternSnapShotLineType

Familien: F03, F34. Member: `DashedLine`, `DefualtLine`, `DottedLine`.

### ApiTypes.PatternSnapShotPaperPreset

Familien: F03, F34. Member: `A3`, `A4`, `B4`, `B5`, `Custom`, `Legal`, `Letter`, `Tabloid`, `WideFormat_24`, `WideFormat_36`, `WideFormat_44`, `oneToOne`.

### ApiTypes.PatternSnapShotPaperUnit

Familien: F03, F34. Member: `Centimeters`, `Inches`, `Milimeters`, `Pixel`.

### ApiTypes.PatternSnapShotPrintType

Familien: F03, F34. Member: `ActualSize`, `ShrinkToFit`.

### ApiTypes.PatternSnapShotSizeOption

Familien: F03, F34. Member: `m_height`, `m_orientation`, `m_paperPreset`, `m_resolution`, `m_unit`, `m_width`.

### ApiTypes.PropertyEditorContextOptions

Familien: F02. Member: `mapType`, `materialSide`.

### ApiTypes.RenderImageVideoOptions

Familien: F27. Member: `m_AnimationFPS`, `m_ColorHex`, `m_Colorway`, `m_FileName`, `m_FilePath`, `m_FrameDuration`, `m_Height`, `m_ImageCount`, `m_ImageFormat`, `m_ImageSize`, `m_ImageVideo`, `m_Orientation`, `m_Region`, `m_Resolution`, `m_RotationAngle`, `m_RotationAxis`, `m_RotationAxisX`, `m_RotationAxisZ`, `m_RotationDirection`, `m_Texture`, `m_TotalDuration`, `m_Unit`, `m_VideoFormat`, `m_ViewPoint`, `m_Width`, `m_bAnimSaveGIF`, `m_bAnimationSaveVideo`, `m_bBackgroundCrop`, `m_bMaintainRatio`, `m_bPanaromicColorways`, `m_bPanaromicCustomView`, `m_bSaveGIF`, `m_bSaveHtml`, `m_bTransparency`, `m_bTurnTableSaveVideo`.

### ApiTypes.RenderPropertyOptions

Familien: F27. Member: `m_BurnValue`, `m_ColorMappingType`, `m_ImageFilterSize`, `m_LightQuality`, `m_MaterialQuality`, `m_MaxRenderTime`, `m_NoiseThreshold`, `m_RenderEngineType`, `m_SeamPuckeringIntensity`, `m_bCPUSupporting`, `m_bKnitWearFrustumCulling`, `m_bKnitWearLOD`, `m_bLinearWorkFlow`, `m_bLowGPUPriority`.

### ApiTypes.SeamlinePairGroupResult

Familien: F02. Member: `SEAMLINE_PAIR_ERROR_CREATE_FAILED`, `SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT`, `SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE`, `SEAMLINE_PAIR_ERROR_INVALID_LINE`, `SEAMLINE_PAIR_ERROR_INVALID_PATTERN`, `SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR`, `SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE`, `SEAMLINE_PAIR_SUCCESS`, `name`, `value`.

### ApiTypes.TextureMapTarget

Familien: F17. Member: `TEXTURE_MAP_BASE_COLOR`, `TEXTURE_MAP_DISPLACEMENT`, `TEXTURE_MAP_METALNESS`, `TEXTURE_MAP_NORMAL`, `TEXTURE_MAP_OPACITY`, `TEXTURE_MAP_ROUGHNESS`, `name`, `value`.

### ApiTypes.TransformOptions

Familien: F17. Member: `angle`, `aspectRatioFixed`, `heightMm`, `heightPercent`, `posX`, `posY`, `widthMm`, `widthPercent`.

### ApiTypes.VideoExportOption

Familien: F28. Member: `endFrame`, `fps`, `height`, `startFrame`, `width`.

### ApiTypes.WELD_TYPE

Familien: F28. Member: `DEFAULT_WELDED`, `FULLY_UNWELDED`, `FULLY_WELDED`, `SELECTED_WELDED`, `name`, `value`.

### ApiTypes.WindControllerOptions

Familien: F26. Member: `bWindActive`, `decay`, `frequency`, `rotationX`, `rotationY`, `rotationZ`, `strength`, `turbulence`, `windType`, `x`, `y`, `z`.

### ApiTypes.ZipperObjectType

Familien: F22. Member: `ZIPPER_OBJECT_BOTTOM_CLOSED_STOPPER`, `ZIPPER_OBJECT_BOTTOM_OPEN_STOPPER`, `ZIPPER_OBJECT_PULLER`, `ZIPPER_OBJECT_SLIDER`, `ZIPPER_OBJECT_SLIDER_PULLER`, `ZIPPER_OBJECT_TEETH`, `ZIPPER_OBJECT_TOP_STOPPER`, `name`, `value`.

### ApiTypes.ZipperScaleUnit

Familien: F22. Member: `ZIPPER_SCALE_8_6_FEET`, `ZIPPER_SCALE_8_FEET`, `ZIPPER_SCALE_AUTO`, `ZIPPER_SCALE_CM`, `ZIPPER_SCALE_FEET`, `ZIPPER_SCALE_INCH`, `ZIPPER_SCALE_M`, `ZIPPER_SCALE_MM`, `name`, `value`.

