PhyRC 2027 submission: closed-loop controller (perception -> object-frame motion plan -> whole-body QP).

Run (official command):
  ./run.sh python /scripts/evaluate_policy.py --policy <folder>/policy.py --checkpoint <folder>/checkpoint.npz \
      --seeds <seeds> --seconds 900

Contents
  policy.py            load_policy() adapter and ControlLoop: the step loop (find the shirt, grasp, flip, carry, dress),
                       the safety stop on tilt (the gripper opens too, except while both robots carry the shirt),
                       and the move of each robot through a whole-body QP with control-barrier clearance constraints
                       to the measured tables, the measured manikin cloud and the other robot.
                       ControlLoop is assembled from the skill modules below.
  params.py            every constant of the controller, with where its value comes from.
  demo035.py           keyframes of our friction-0.35 teleop demo (public observations only), used by steps 2 and 5.
  ctrl_util.py         helpers: tracking errors, fingertip speed limits, carrot profiles, tilt, standing poses.
  scene.py             tables, manikin cloud and shirt measurement from the cameras; obstacles.
  skill_grasp.py       grasp: the demo grasp around the measured hem corner, the lift test, retries.
  skill_carry.py       carry: navigation, the carry legs, the approach planner, the formation.
  skill_dress.py       dressing waypoints: threading (step 1), head/pull/down (steps 3-4), exits and holds.
  skill_regrasp.py     regrasp cycles of both robots (the hem beside the head in step 3) and per-arm strokes.
  skill_step2.py       relocation of a robot around the manikin; step 2 (hem behind the shoulder, collar push, hem
                       down the back, collar strokes) and step 5 (collar front down) from the friction-0.35 demo.
  geom.py, perception.py, environment.py, formation.py, approach.py, kinematics.py, motion.py, plan.py
                       perception (RGB-D of the 5 allowed cameras), table detection, A* formation planner and
                       approach planner for the carry, forward
                       kinematics of the published robot model, QP task controller.
  dressing.py, body_model.py
                       manikin anatomy measured in depth (per-arm direction, length, top ridge) and the dressing
                       waypoints computed from it.
  dress_state.py, shirt_state.py
                       closed-loop dressing state from the head cameras: arm coverage along each arm (only observed
                       samples count; occluded stretches are unknown) and cloth/bare probes on the measured body.
  stretch4_model.json  robot link frames and collision points extracted from the published robot asset.
  checkpoint.npz       motion plan extracted from one of our teleop demonstrations (see below). No neural network.

Information used at inference: only the allowed observations (rgb, depth, depth_valid, joint state, the base pose and
twist of both robots, fingertip/grasp pose in the base frame, controller targets, gripper intent, previous action,
time). The policy controls both robots, so it uses the base pose of both. No cloth particles, ground-truth poses of
the shirt/manikin/chair, segmentation, audit files or evaluator output.

How the demonstration is used
  - plan.py reads the PUBLIC observations and actions (policy.hdf5) of our own teleop demonstration f99799. The same
    perception code measures, on the demo's own images, the shirt position, the two hem corners, the table height and
    the manikin pose. The demo motion is split into segments attached to the object they act on (table/shirt, hem
    corner, manikin) and stored relative to those measurements.
  - At run time the same quantities are measured again from the current images (the hem corners from the same
    viewpoint as in the demo), each segment is transformed by the difference between the two measurements, and the
    robots track it in closed loop through the QP (samples the fingertips are already within 1.5 cm of count as
    reached, so the tracked path stays within 1.5 cm of the demo's; a sample with a gripper command is always reached). After the grasp, a 4 cm test lift checks with the cameras that the cloth rose with the fingers; a
    robot that missed opens and re-grasps with a camera-only grasp skill. Nothing is replayed open loop and nothing
    from the raw archive or the simulator state is used.
  - The demo was chosen because it dressed fully and, by forward kinematics on its public observations, the robots
    never came closer than 2 cm to each other.
  - Dressing waypoints come from the anatomy measured in depth; a few offsets were tuned with Bayesian optimisation
    using evaluator scores as the training reward (rule 3). During development, simulator ground truth was
    used only offline to diagnose perception and grasp errors (which cloth layer was held, perception error vs. the
    manikin mesh); no ground-truth value is used as an input, a label or a constant in this code.

Carry: approach planned with the robots' own geometry
  While both robots hold the hem, the pair moves as one rigid body (hem midpoint and direction). The last part of the
  carry, into the dressing start pose in front of the manikin, is planned with the geometry the safety QP checks: the
  collision points of every link of both robots (published robot model and joint positions) must keep the QP's
  clearances to the measured manikin cloud and tables. A shortest-path search backwards from the dressing start pose
  (approach.py, on distance fields of the cloud and the tables) gives every pose from which that pose can be reached;
  the waiting point of the carry is chosen among them, at least 0.6 m out and with room for the formation as carried
  and for the bases to turn there, and the last leg follows the planned path, re-planned on the cloud fused from the
  head cameras when the leg starts or stalls. Until the head cameras have seen the legs, knees and chair, their box
  around the manikin counts as occupied for the A* leg from the table (formation.py). If the planner finds nothing or
  fails, the carry falls back to a straight last leg. Inputs are the allowed depth images, joint states and base poses.

Dressing: closed-loop exits and retries
  The hem tips follow the dressing waypoints with a shared carrot that only advances while both fingertips keep up.
  Waypoints end when reached or when the fingertips make no progress, and every retry below is triggered by the head
  cameras (arm coverage along each arm, dress_state.py; cloth/bare probes on the body, shirt_state.py) or by the robots'
  own fingertip state. No score or ground truth is an input of the policy.
  - 'thread', 'pull' and 'down': the carrot is limited by the actuators' fingertip speed and by DRESS_SPEED (0.18 m/s),
    so the cloth has time to slide along the arms and over the head at friction 0.35.
  - 'lift' and 'tips' (and their redo 'relift'/'retips') count as reached only when the leading fingertips are also
    within 1 cm of the waypoint height (TIPS_Z_TOL); otherwise they end without progress.
  - 'tips': if a hand rests on the hem edge, or the +x hand is not fully covered, when 'tips' ends, the robots back the
    tips out and redo 'lift'/'tips' 2 cm higher (TIPS_RETRY_DZ), once.
  - 'thread': on a stall, the hem goes back to the raised 'tips' point and threads again at that height, as long as
    each attempt ends no worse than the one before (at most PULL_EXTEND attempts). Both robots always move together.
  - 'thread': if the head cameras see a hand that was covered in this pass bare again (the hem slipped under it), both
    robots lift the tips off, redo 'lift'/'tips' higher and thread again, once; later slips raise the hem 3 cm and go
    back to the raised 'tips' point.
  - leaving 'thread' with an arm not seen in the shirt (the latest measurement of a covered hand counts as in): both
    robots back the tips out, redo 'lift'/'tips' 2 cm higher and thread again together, once.
  - leaving 'thread' while the head cameras see robot_0's shoulder covered by at most half its probes: back to the
    raised 'tips' point and thread again (same attempt rule).
  - step 3 (throat stroke): once both robots hold the back hem beside the head, robot_1's cameras look for the hem
    where it lies across the throat (yellow stripe on the midline, below both grippers). robot_1 lets go of its end,
    grasps the hem there and strokes it forward, away from the face, and up, then over the head top ('raise'), with the
    displacements of a stroke in our teleop demo df3bdf (public observations). If the hem is not seen there, or the
    cameras already see it on the head top, the plain head / pull / down is used.
  - 'down': a stalled or timed-out attempt goes back to the previous waypoint and tries again, as long as each attempt
    ends no worse than the one before (at most PULL_EXTEND attempts). 'raise' and 'pull' are not retried: 'raise' ends
    when reached, without progress or at its timeout; 'pull' holds under load until its timeout and then moves on; only
    a pull that reached its target is extended while a hand is still in its cuff.
  - 'pull' reaching its target at once, never under load: both robots let go, grasp the hem beside the head again and
    repeat step 3, once.
  - grasp beside the head: a robot whose cameras see no cloth at its stations grasps again where it held the hem.
  - end of 'down': if the head cameras still see the shirt on the head, both robots let go, grasp the hem beside the
    head again and repeat step 3, once.
  - 'head': moves on once both arms are seen covered and the releasing fingertip is within 18 cm of its target.

Dressing sequence (shirt-manikin friction 0.35)
  The dressing follows
  our own teleoperation demonstration recorded at friction 0.35 (20261123T080035_769920Z_883feb, 50/50). Its keyframes
  are in demo035.py and come only from its PUBLIC observations: fingertip_position_base + base_pose_world of both
  robots, gripper commands and wrist joints, expressed in the demo's manikin frame measured with this policy's own camera
  pipeline, and relative to the demo's hands measured by measure_anatomy on its images. No simulator ground truth, audit
  data or evaluator output is used as an input, a label or a constant.
  1. Thread both arms (retries above).
  2. Hands out (demo): robot_0 takes the hem behind the shoulder; robot_1 lets go, drives round to the front and, with an
     open gripper, pushes the collar (the yellow V-neck seen by the head cameras; if it is not seen, taken on the hands'
     line) back along the midline to the demo's push end; robot_0 takes the hem down the back and up again; robot_1
     strokes the collar.
  3. Both robots grasp the hem beside the head; robot_1 regrasps the hem at the throat and strokes it forward, up and
     over the head (demo df3bdf), then raise / pull / down (retries above).
  4. Both keep holding the shirt down the back.
  5. (demo) robot_1 goes round to the front, grasps the collar front (the lowest yellow point the cameras see in front of
     the face when it sits above the demo's throat height, otherwise the demo's point) and pulls it down to the chest.
  Every keyframe is tracked closed loop through the whole-body QP. Each one ends when reached or without progress.
  Code layout: policy.py (adapter and control loop) with params.py, demo035.py, ctrl_util.py, scene.py and
  skill_{grasp,carry,dress,regrasp,step2}.py.
