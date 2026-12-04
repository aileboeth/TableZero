// Register every front-end game stage here. Games without an entry fall back to
// the shell's GenericStage + schema-driven action forms.
import { registerStage } from "../shell/stage/registry";
import { spaceImpostorStage } from "./space_impostor";
import { trustBetrayalStage } from "./trust_betrayal";
import { werewolfStage } from "./werewolf";

registerStage(spaceImpostorStage);
registerStage(werewolfStage);
registerStage(trustBetrayalStage);
