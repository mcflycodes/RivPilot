#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_2567502588728212386) {
   out_2567502588728212386[0] = delta_x[0] + nom_x[0];
   out_2567502588728212386[1] = delta_x[1] + nom_x[1];
   out_2567502588728212386[2] = delta_x[2] + nom_x[2];
   out_2567502588728212386[3] = delta_x[3] + nom_x[3];
   out_2567502588728212386[4] = delta_x[4] + nom_x[4];
   out_2567502588728212386[5] = delta_x[5] + nom_x[5];
   out_2567502588728212386[6] = delta_x[6] + nom_x[6];
   out_2567502588728212386[7] = delta_x[7] + nom_x[7];
   out_2567502588728212386[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_1414447909660130646) {
   out_1414447909660130646[0] = -nom_x[0] + true_x[0];
   out_1414447909660130646[1] = -nom_x[1] + true_x[1];
   out_1414447909660130646[2] = -nom_x[2] + true_x[2];
   out_1414447909660130646[3] = -nom_x[3] + true_x[3];
   out_1414447909660130646[4] = -nom_x[4] + true_x[4];
   out_1414447909660130646[5] = -nom_x[5] + true_x[5];
   out_1414447909660130646[6] = -nom_x[6] + true_x[6];
   out_1414447909660130646[7] = -nom_x[7] + true_x[7];
   out_1414447909660130646[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_4745506281093982736) {
   out_4745506281093982736[0] = 1.0;
   out_4745506281093982736[1] = 0.0;
   out_4745506281093982736[2] = 0.0;
   out_4745506281093982736[3] = 0.0;
   out_4745506281093982736[4] = 0.0;
   out_4745506281093982736[5] = 0.0;
   out_4745506281093982736[6] = 0.0;
   out_4745506281093982736[7] = 0.0;
   out_4745506281093982736[8] = 0.0;
   out_4745506281093982736[9] = 0.0;
   out_4745506281093982736[10] = 1.0;
   out_4745506281093982736[11] = 0.0;
   out_4745506281093982736[12] = 0.0;
   out_4745506281093982736[13] = 0.0;
   out_4745506281093982736[14] = 0.0;
   out_4745506281093982736[15] = 0.0;
   out_4745506281093982736[16] = 0.0;
   out_4745506281093982736[17] = 0.0;
   out_4745506281093982736[18] = 0.0;
   out_4745506281093982736[19] = 0.0;
   out_4745506281093982736[20] = 1.0;
   out_4745506281093982736[21] = 0.0;
   out_4745506281093982736[22] = 0.0;
   out_4745506281093982736[23] = 0.0;
   out_4745506281093982736[24] = 0.0;
   out_4745506281093982736[25] = 0.0;
   out_4745506281093982736[26] = 0.0;
   out_4745506281093982736[27] = 0.0;
   out_4745506281093982736[28] = 0.0;
   out_4745506281093982736[29] = 0.0;
   out_4745506281093982736[30] = 1.0;
   out_4745506281093982736[31] = 0.0;
   out_4745506281093982736[32] = 0.0;
   out_4745506281093982736[33] = 0.0;
   out_4745506281093982736[34] = 0.0;
   out_4745506281093982736[35] = 0.0;
   out_4745506281093982736[36] = 0.0;
   out_4745506281093982736[37] = 0.0;
   out_4745506281093982736[38] = 0.0;
   out_4745506281093982736[39] = 0.0;
   out_4745506281093982736[40] = 1.0;
   out_4745506281093982736[41] = 0.0;
   out_4745506281093982736[42] = 0.0;
   out_4745506281093982736[43] = 0.0;
   out_4745506281093982736[44] = 0.0;
   out_4745506281093982736[45] = 0.0;
   out_4745506281093982736[46] = 0.0;
   out_4745506281093982736[47] = 0.0;
   out_4745506281093982736[48] = 0.0;
   out_4745506281093982736[49] = 0.0;
   out_4745506281093982736[50] = 1.0;
   out_4745506281093982736[51] = 0.0;
   out_4745506281093982736[52] = 0.0;
   out_4745506281093982736[53] = 0.0;
   out_4745506281093982736[54] = 0.0;
   out_4745506281093982736[55] = 0.0;
   out_4745506281093982736[56] = 0.0;
   out_4745506281093982736[57] = 0.0;
   out_4745506281093982736[58] = 0.0;
   out_4745506281093982736[59] = 0.0;
   out_4745506281093982736[60] = 1.0;
   out_4745506281093982736[61] = 0.0;
   out_4745506281093982736[62] = 0.0;
   out_4745506281093982736[63] = 0.0;
   out_4745506281093982736[64] = 0.0;
   out_4745506281093982736[65] = 0.0;
   out_4745506281093982736[66] = 0.0;
   out_4745506281093982736[67] = 0.0;
   out_4745506281093982736[68] = 0.0;
   out_4745506281093982736[69] = 0.0;
   out_4745506281093982736[70] = 1.0;
   out_4745506281093982736[71] = 0.0;
   out_4745506281093982736[72] = 0.0;
   out_4745506281093982736[73] = 0.0;
   out_4745506281093982736[74] = 0.0;
   out_4745506281093982736[75] = 0.0;
   out_4745506281093982736[76] = 0.0;
   out_4745506281093982736[77] = 0.0;
   out_4745506281093982736[78] = 0.0;
   out_4745506281093982736[79] = 0.0;
   out_4745506281093982736[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_2004814495902435089) {
   out_2004814495902435089[0] = state[0];
   out_2004814495902435089[1] = state[1];
   out_2004814495902435089[2] = state[2];
   out_2004814495902435089[3] = state[3];
   out_2004814495902435089[4] = state[4];
   out_2004814495902435089[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_2004814495902435089[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_2004814495902435089[7] = state[7];
   out_2004814495902435089[8] = state[8];
}
void F_fun(double *state, double dt, double *out_5341504292441563888) {
   out_5341504292441563888[0] = 1;
   out_5341504292441563888[1] = 0;
   out_5341504292441563888[2] = 0;
   out_5341504292441563888[3] = 0;
   out_5341504292441563888[4] = 0;
   out_5341504292441563888[5] = 0;
   out_5341504292441563888[6] = 0;
   out_5341504292441563888[7] = 0;
   out_5341504292441563888[8] = 0;
   out_5341504292441563888[9] = 0;
   out_5341504292441563888[10] = 1;
   out_5341504292441563888[11] = 0;
   out_5341504292441563888[12] = 0;
   out_5341504292441563888[13] = 0;
   out_5341504292441563888[14] = 0;
   out_5341504292441563888[15] = 0;
   out_5341504292441563888[16] = 0;
   out_5341504292441563888[17] = 0;
   out_5341504292441563888[18] = 0;
   out_5341504292441563888[19] = 0;
   out_5341504292441563888[20] = 1;
   out_5341504292441563888[21] = 0;
   out_5341504292441563888[22] = 0;
   out_5341504292441563888[23] = 0;
   out_5341504292441563888[24] = 0;
   out_5341504292441563888[25] = 0;
   out_5341504292441563888[26] = 0;
   out_5341504292441563888[27] = 0;
   out_5341504292441563888[28] = 0;
   out_5341504292441563888[29] = 0;
   out_5341504292441563888[30] = 1;
   out_5341504292441563888[31] = 0;
   out_5341504292441563888[32] = 0;
   out_5341504292441563888[33] = 0;
   out_5341504292441563888[34] = 0;
   out_5341504292441563888[35] = 0;
   out_5341504292441563888[36] = 0;
   out_5341504292441563888[37] = 0;
   out_5341504292441563888[38] = 0;
   out_5341504292441563888[39] = 0;
   out_5341504292441563888[40] = 1;
   out_5341504292441563888[41] = 0;
   out_5341504292441563888[42] = 0;
   out_5341504292441563888[43] = 0;
   out_5341504292441563888[44] = 0;
   out_5341504292441563888[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_5341504292441563888[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_5341504292441563888[47] = -dt*stiffness_front*state[0]/state[1];
   out_5341504292441563888[48] = -dt*stiffness_front*state[0]/state[1];
   out_5341504292441563888[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_5341504292441563888[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_5341504292441563888[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_5341504292441563888[52] = dt*stiffness_front*state[0]/state[1];
   out_5341504292441563888[53] = -9.8100000000000005*dt;
   out_5341504292441563888[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_5341504292441563888[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_5341504292441563888[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_5341504292441563888[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_5341504292441563888[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_5341504292441563888[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_5341504292441563888[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_5341504292441563888[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_5341504292441563888[62] = 0;
   out_5341504292441563888[63] = 0;
   out_5341504292441563888[64] = 0;
   out_5341504292441563888[65] = 0;
   out_5341504292441563888[66] = 0;
   out_5341504292441563888[67] = 0;
   out_5341504292441563888[68] = 0;
   out_5341504292441563888[69] = 0;
   out_5341504292441563888[70] = 1;
   out_5341504292441563888[71] = 0;
   out_5341504292441563888[72] = 0;
   out_5341504292441563888[73] = 0;
   out_5341504292441563888[74] = 0;
   out_5341504292441563888[75] = 0;
   out_5341504292441563888[76] = 0;
   out_5341504292441563888[77] = 0;
   out_5341504292441563888[78] = 0;
   out_5341504292441563888[79] = 0;
   out_5341504292441563888[80] = 1;
}
void h_25(double *state, double *unused, double *out_4109275494112855511) {
   out_4109275494112855511[0] = state[6];
}
void H_25(double *state, double *unused, double *out_6149874061780415343) {
   out_6149874061780415343[0] = 0;
   out_6149874061780415343[1] = 0;
   out_6149874061780415343[2] = 0;
   out_6149874061780415343[3] = 0;
   out_6149874061780415343[4] = 0;
   out_6149874061780415343[5] = 0;
   out_6149874061780415343[6] = 1;
   out_6149874061780415343[7] = 0;
   out_6149874061780415343[8] = 0;
}
void h_24(double *state, double *unused, double *out_8110513319034789232) {
   out_8110513319034789232[0] = state[4];
   out_8110513319034789232[1] = state[5];
}
void H_24(double *state, double *unused, double *out_6620331543823754067) {
   out_6620331543823754067[0] = 0;
   out_6620331543823754067[1] = 0;
   out_6620331543823754067[2] = 0;
   out_6620331543823754067[3] = 0;
   out_6620331543823754067[4] = 1;
   out_6620331543823754067[5] = 0;
   out_6620331543823754067[6] = 0;
   out_6620331543823754067[7] = 0;
   out_6620331543823754067[8] = 0;
   out_6620331543823754067[9] = 0;
   out_6620331543823754067[10] = 0;
   out_6620331543823754067[11] = 0;
   out_6620331543823754067[12] = 0;
   out_6620331543823754067[13] = 0;
   out_6620331543823754067[14] = 1;
   out_6620331543823754067[15] = 0;
   out_6620331543823754067[16] = 0;
   out_6620331543823754067[17] = 0;
}
void h_30(double *state, double *unused, double *out_3771997156641193674) {
   out_3771997156641193674[0] = state[4];
}
void H_30(double *state, double *unused, double *out_6279213008923655413) {
   out_6279213008923655413[0] = 0;
   out_6279213008923655413[1] = 0;
   out_6279213008923655413[2] = 0;
   out_6279213008923655413[3] = 0;
   out_6279213008923655413[4] = 1;
   out_6279213008923655413[5] = 0;
   out_6279213008923655413[6] = 0;
   out_6279213008923655413[7] = 0;
   out_6279213008923655413[8] = 0;
}
void h_26(double *state, double *unused, double *out_1453910059194131273) {
   out_1453910059194131273[0] = state[7];
}
void H_26(double *state, double *unused, double *out_8555366693055080049) {
   out_8555366693055080049[0] = 0;
   out_8555366693055080049[1] = 0;
   out_8555366693055080049[2] = 0;
   out_8555366693055080049[3] = 0;
   out_8555366693055080049[4] = 0;
   out_8555366693055080049[5] = 0;
   out_8555366693055080049[6] = 0;
   out_8555366693055080049[7] = 1;
   out_8555366693055080049[8] = 0;
}
void h_27(double *state, double *unused, double *out_9071655491794148743) {
   out_9071655491794148743[0] = state[3];
}
void H_27(double *state, double *unused, double *out_8453976320724080324) {
   out_8453976320724080324[0] = 0;
   out_8453976320724080324[1] = 0;
   out_8453976320724080324[2] = 0;
   out_8453976320724080324[3] = 1;
   out_8453976320724080324[4] = 0;
   out_8453976320724080324[5] = 0;
   out_8453976320724080324[6] = 0;
   out_8453976320724080324[7] = 0;
   out_8453976320724080324[8] = 0;
}
void h_29(double *state, double *unused, double *out_735211105196860989) {
   out_735211105196860989[0] = state[1];
}
void H_29(double *state, double *unused, double *out_5768981664609263229) {
   out_5768981664609263229[0] = 0;
   out_5768981664609263229[1] = 1;
   out_5768981664609263229[2] = 0;
   out_5768981664609263229[3] = 0;
   out_5768981664609263229[4] = 0;
   out_5768981664609263229[5] = 0;
   out_5768981664609263229[6] = 0;
   out_5768981664609263229[7] = 0;
   out_5768981664609263229[8] = 0;
}
void h_28(double *state, double *unused, double *out_8089571398458850631) {
   out_8089571398458850631[0] = state[0];
}
void H_28(double *state, double *unused, double *out_7595363392030757813) {
   out_7595363392030757813[0] = 1;
   out_7595363392030757813[1] = 0;
   out_7595363392030757813[2] = 0;
   out_7595363392030757813[3] = 0;
   out_7595363392030757813[4] = 0;
   out_7595363392030757813[5] = 0;
   out_7595363392030757813[6] = 0;
   out_7595363392030757813[7] = 0;
   out_7595363392030757813[8] = 0;
}
void h_31(double *state, double *unused, double *out_4387385187150884481) {
   out_4387385187150884481[0] = state[8];
}
void H_31(double *state, double *unused, double *out_6119228099903454915) {
   out_6119228099903454915[0] = 0;
   out_6119228099903454915[1] = 0;
   out_6119228099903454915[2] = 0;
   out_6119228099903454915[3] = 0;
   out_6119228099903454915[4] = 0;
   out_6119228099903454915[5] = 0;
   out_6119228099903454915[6] = 0;
   out_6119228099903454915[7] = 0;
   out_6119228099903454915[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_2567502588728212386) {
  err_fun(nom_x, delta_x, out_2567502588728212386);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_1414447909660130646) {
  inv_err_fun(nom_x, true_x, out_1414447909660130646);
}
void car_H_mod_fun(double *state, double *out_4745506281093982736) {
  H_mod_fun(state, out_4745506281093982736);
}
void car_f_fun(double *state, double dt, double *out_2004814495902435089) {
  f_fun(state,  dt, out_2004814495902435089);
}
void car_F_fun(double *state, double dt, double *out_5341504292441563888) {
  F_fun(state,  dt, out_5341504292441563888);
}
void car_h_25(double *state, double *unused, double *out_4109275494112855511) {
  h_25(state, unused, out_4109275494112855511);
}
void car_H_25(double *state, double *unused, double *out_6149874061780415343) {
  H_25(state, unused, out_6149874061780415343);
}
void car_h_24(double *state, double *unused, double *out_8110513319034789232) {
  h_24(state, unused, out_8110513319034789232);
}
void car_H_24(double *state, double *unused, double *out_6620331543823754067) {
  H_24(state, unused, out_6620331543823754067);
}
void car_h_30(double *state, double *unused, double *out_3771997156641193674) {
  h_30(state, unused, out_3771997156641193674);
}
void car_H_30(double *state, double *unused, double *out_6279213008923655413) {
  H_30(state, unused, out_6279213008923655413);
}
void car_h_26(double *state, double *unused, double *out_1453910059194131273) {
  h_26(state, unused, out_1453910059194131273);
}
void car_H_26(double *state, double *unused, double *out_8555366693055080049) {
  H_26(state, unused, out_8555366693055080049);
}
void car_h_27(double *state, double *unused, double *out_9071655491794148743) {
  h_27(state, unused, out_9071655491794148743);
}
void car_H_27(double *state, double *unused, double *out_8453976320724080324) {
  H_27(state, unused, out_8453976320724080324);
}
void car_h_29(double *state, double *unused, double *out_735211105196860989) {
  h_29(state, unused, out_735211105196860989);
}
void car_H_29(double *state, double *unused, double *out_5768981664609263229) {
  H_29(state, unused, out_5768981664609263229);
}
void car_h_28(double *state, double *unused, double *out_8089571398458850631) {
  h_28(state, unused, out_8089571398458850631);
}
void car_H_28(double *state, double *unused, double *out_7595363392030757813) {
  H_28(state, unused, out_7595363392030757813);
}
void car_h_31(double *state, double *unused, double *out_4387385187150884481) {
  h_31(state, unused, out_4387385187150884481);
}
void car_H_31(double *state, double *unused, double *out_6119228099903454915) {
  H_31(state, unused, out_6119228099903454915);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
